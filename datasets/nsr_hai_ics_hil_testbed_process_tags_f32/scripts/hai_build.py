#!/usr/bin/env python3
"""Build float32 per-file tag samples from pinned HAI CSV recordings.

One sample = one tag column of one time-continuous source CSV, in file row
order. Columns are located by header name. Every file must advance by exactly
one second per row. Blank, non-numeric or non-finite values, short rows and
cadence breaks are fatal. A (file, tag) sample whose single most frequent
float32 value covers >= 80% of rows is not emitted and is recorded as
dropped in the build stats (uniform rule for all series).

Overlap deduplication: within one HAI version, recordings are processed in
order of their first timestamp. A row whose timestamp is not strictly later
than the last timestamp already emitted by an earlier recording of the same
version is skipped, and its float32 value must be bit-identical to the value
already emitted at that timestamp (otherwise the build fails). In HAI 21.03,
train1 repeats the last row of test2 and test3 repeats the last 43,201 rows
of train1. The fill rule is applied to the emitted rows.
"""
from __future__ import annotations

import argparse
import array
import collections
import csv
import datetime as dt
import gzip
import hashlib
import io
import json
import math
import os
import shutil
import struct
import sys
from pathlib import Path

DATASET_ID = "nsr_hai_ics_hil_testbed_process_tags_f32"
SERIES = [
    ("hai_p4_st_po_f32", "P4_ST_PO", ("21.03", "22.04", "23.05")),
    ("hai_p1_pp04_f32", "P1_PP04", ("22.04", "23.05")),
]
FILL_MAX = 0.80
ONE_SECOND = dt.timedelta(seconds=1)


def load_sources(path: Path) -> list[dict]:
    with path.open(newline="") as f:
        rows = list(csv.DictReader(f, delimiter="\t"))
    return [r for r in rows if r["version"] != "license"]


def sample_stem(version: str, rel: str) -> str:
    name = os.path.basename(rel)
    for suffix in (".csv.gz", ".csv"):
        if name.endswith(suffix):
            name = name[: -len(suffix)]
    return f"hai{version.replace('.', '')}_{name.replace('-', '_')}"


def open_text(path: Path):
    if path.name.endswith(".gz"):
        return io.TextIOWrapper(gzip.open(path, "rb"), encoding="utf-8", newline="")
    return path.open("r", encoding="utf-8", newline="")


def read_first_ts(path: Path) -> dt.datetime:
    with open_text(path) as f:
        reader = csv.reader(f)
        next(reader)
        row = next(reader)
    return dt.datetime.fromisoformat(row[0].strip())


def f32_bits(x: float) -> bytes:
    return struct.pack("<f", x)


def lookup_emitted(emitted: list, ts: dt.datetime, tag: str) -> float:
    for start, n, vals in emitted:
        off = (ts - start) // ONE_SECOND
        if start <= ts and off < n:
            return vals[tag][off]
    raise SystemExit(f"overlap row at {ts} has no emitted counterpart")


def parse_file(path: Path, tags: list[str], cutoff, emitted: list) -> dict:
    with open_text(path) as f:
        reader = csv.reader(f)
        header = [h.strip().lstrip("\ufeff") for h in next(reader)]
        if header[0] not in ("time", "timestamp"):
            raise SystemExit(f"{path}: first column is {header[0]!r}, expected time/timestamp")
        idx = {}
        for tag in tags:
            if header.count(tag) != 1:
                raise SystemExit(f"{path}: tag {tag} occurs {header.count(tag)} times in header")
            idx[tag] = header.index(tag)
        vals = {tag: array.array("f") for tag in tags}
        ncol = len(header)
        prev = None
        first_ts = last_ts = None
        first_dt = None
        nrows = skipped = 0
        for lineno, row in enumerate(reader, start=2):
            if not row:
                raise SystemExit(f"{path}:{lineno}: empty row")
            if len(row) != ncol:
                raise SystemExit(f"{path}:{lineno}: {len(row)} fields, header has {ncol}")
            ts_text = row[0].strip()
            try:
                ts = dt.datetime.fromisoformat(ts_text)
            except ValueError:
                raise SystemExit(f"{path}:{lineno}: unparseable timestamp {ts_text!r}")
            if prev is not None and ts - prev != ONE_SECOND:
                raise SystemExit(f"{path}:{lineno}: cadence break {prev} -> {ts}")
            prev = ts
            row_vals = {}
            for tag, i in idx.items():
                text = row[i].strip()
                try:
                    x = float(text)
                except ValueError:
                    raise SystemExit(f"{path}:{lineno}: {tag} value {text!r} is not numeric")
                if not math.isfinite(x):
                    raise SystemExit(f"{path}:{lineno}: {tag} value {text!r} is not finite")
                row_vals[tag] = x
            if cutoff is not None and ts <= cutoff:
                if nrows:
                    raise SystemExit(f"{path}:{lineno}: overlap row after emitted rows")
                for tag, x in row_vals.items():
                    if f32_bits(x) != f32_bits(lookup_emitted(emitted, ts, tag)):
                        raise SystemExit(f"{path}:{lineno}: overlap row {ts_text} {tag}={x!r} differs "
                                         "from the value already emitted at that timestamp")
                skipped += 1
                continue
            if first_ts is None:
                first_ts, first_dt = ts_text, ts
            last_ts = ts_text
            for tag, x in row_vals.items():
                vals[tag].append(x)
            nrows += 1
    if nrows == 0:
        raise SystemExit(f"{path}: no data rows left after overlap removal")
    return {"rows": nrows, "skipped": skipped, "first_ts": first_ts, "last_ts": last_ts,
            "first_dt": first_dt, "last_dt": prev, "ncols": ncol, "values": vals}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--sources", required=True)
    args = ap.parse_args()
    data_root = Path(args.data_root)
    dl = data_root / "downloads" / DATASET_ID
    samples_root = data_root / "samples" / DATASET_ID
    index_dir = data_root / "index" / DATASET_ID
    filtered_dir = data_root / "filtered" / DATASET_ID
    for d in (samples_root, index_dir, filtered_dir):
        if d.exists():
            shutil.rmtree(d)
        d.mkdir(parents=True)
    for sid, _, _ in SERIES:
        (samples_root / sid).mkdir()

    index_rows = []
    stats = {"fill_max": FILL_MAX, "files": [], "dropped": []}
    srcs = load_sources(Path(args.sources))
    for src in srcs:
        path = dl / src["path"]
        if not path.is_file() or path.stat().st_size != int(src["size_bytes"]):
            raise SystemExit(f"missing or wrong-size local source {path}; run download.sh")
        src["_first"] = read_first_ts(path)
    versions_order = list(dict.fromkeys(s["version"] for s in srcs))
    ordered = []
    for v in versions_order:
        ordered += sorted((s for s in srcs if s["version"] == v), key=lambda s: s["_first"])
    emitted_by_version: dict[str, list] = collections.defaultdict(list)
    cutoff_by_version: dict[str, dt.datetime] = {}
    for src in ordered:
        version, rel = src["version"], src["path"]
        path = dl / rel
        wanted = [(sid, tag) for sid, tag, versions in SERIES if version in versions]
        declared = set(src["series"].split(","))
        if {tag for _, tag in wanted} != declared:
            raise SystemExit(f"{rel}: sources.tsv series {declared} disagree with SERIES")
        emitted = emitted_by_version[version]
        parsed = parse_file(path, [tag for _, tag in wanted], cutoff_by_version.get(version), emitted)
        emitted.append((parsed["first_dt"], parsed["rows"], parsed["values"]))
        cutoff_by_version[version] = max(cutoff_by_version.get(version, parsed["last_dt"]), parsed["last_dt"])
        stem = sample_stem(version, rel)
        stats["files"].append({"version": version, "path": rel, "rows": parsed["rows"],
                               "skipped_overlap_rows": parsed["skipped"],
                               "ncols": parsed["ncols"], "first_ts": parsed["first_ts"],
                               "last_ts": parsed["last_ts"]})
        print(f"parsed {rel} rows={parsed['rows']} skipped_overlap={parsed['skipped']} "
              f"{parsed['first_ts']} .. {parsed['last_ts']}", flush=True)
        for sid, tag in wanted:
            a = parsed["values"][tag]
            counts = collections.Counter(a)
            mode_value, mode_n = counts.most_common(1)[0]
            mode_frac = mode_n / len(a)
            if mode_frac >= FILL_MAX:
                stats["dropped"].append({"series_id": sid, "path": rel, "rows": len(a),
                                         "skipped_overlap_rows": parsed["skipped"],
                                         "mode_value": mode_value, "mode_fraction": round(mode_frac, 6)})
                print(f"  drop {sid} {rel}: value {mode_value} fills {mode_frac:.2%}", flush=True)
                continue
            if sys.byteorder != "little":
                a.byteswap()
            payload = a.tobytes()
            if sys.byteorder != "little":
                a.byteswap()
            out_rel = f"samples/{DATASET_ID}/{sid}/{stem}.bin"
            (data_root / out_rel).write_bytes(payload)
            index_rows.append({
                "dataset_id": DATASET_ID, "series_id": sid, "sample_path": out_rel,
                "numeric_kind": "float", "bit_width": 32, "endianness": "little",
                "float_format": "ieee754", "element_size_bytes": 4,
                "sample_size_bytes": len(payload), "value_count": len(a),
                "source_tag": tag, "source_version": version, "source_file": rel,
                "source_hash_kind": src["hash_kind"], "source_hash": src["hash_value"],
                "first_timestamp": parsed["first_ts"], "last_timestamp": parsed["last_ts"],
                "skipped_overlap_rows": parsed["skipped"],
                "min": min(a), "max": max(a), "distinct_values": len(counts),
                "mode_fraction": round(mode_frac, 6),
                "sha256": hashlib.sha256(payload).hexdigest(),
            })
            print(f"  emit {out_rel} values={len(a)} min={min(a)} max={max(a)} mode={mode_frac:.2%}", flush=True)

    index_rows.sort(key=lambda r: (r["series_id"], r["sample_path"]))
    with (index_dir / "samples.jsonl").open("w") as f:
        for r in index_rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    summary = {}
    for sid, _, _ in SERIES:
        rows = [r for r in index_rows if r["series_id"] == sid]
        summary[sid] = {"sample_count": len(rows),
                        "total_size_bytes": sum(r["sample_size_bytes"] for r in rows),
                        "value_count": sum(r["value_count"] for r in rows)}
    stats["series"] = summary
    stats["skipped_overlap_rows_total"] = sum(f["skipped_overlap_rows"] for f in stats["files"])
    (filtered_dir / "build_stats.json").write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n")
    for sid, s in summary.items():
        print(f"series {sid} samples={s['sample_count']} bytes={s['total_size_bytes']} values={s['value_count']}")
    print(f"dropped={len(stats['dropped'])} total_samples={len(index_rows)} "
          f"total_bytes={sum(r['sample_size_bytes'] for r in index_rows)}")


if __name__ == "__main__":
    main()
