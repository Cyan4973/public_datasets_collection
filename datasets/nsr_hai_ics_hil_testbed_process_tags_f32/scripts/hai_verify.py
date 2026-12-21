#!/usr/bin/env python3
"""Independently re-derive and check the HAI float32 tag samples.

Re-reads every pinned source with a separate parser (plain line splitting,
struct.pack('<f') per value, manual timestamp slicing), re-applies the same
policy as the build (fatal blanks / non-finite / cadence breaks, drop a
(file, tag) sample when one value fills >= 80% of rows), and compares the
result byte-for-byte with the emitted samples, the index and the manifest.

Overlap deduplication is re-derived independently: per HAI version, sources
are ordered by their first timestamp; rows at or before the last epoch
already emitted for that version are skipped only if their float32 bytes
equal the bytes already emitted at that epoch. No timestamp may appear in
two samples of the same series. Every P4_ST_PO sample must sit on the S7
27648-count 0-500 lattice (|x - round(x*27648/500)*500/27648| <= 6e-5) for
at least 99.8% of its values.
"""
from __future__ import annotations

import argparse
import collections
import csv
import datetime as dt
import gzip
import hashlib
import json
import math
import struct
import tomllib
from pathlib import Path

DATASET_ID = "nsr_hai_ics_hil_testbed_process_tags_f32"
TAG_OF = {"hai_p4_st_po_f32": "P4_ST_PO", "hai_p1_pp04_f32": "P1_PP04"}
FILL_MAX = 0.80
MIN_VALUES = 1000
LATTICE_TAG = "P4_ST_PO"
LATTICE_STEP = 500.0 / 27648.0
LATTICE_TOL = 6e-5
LATTICE_MIN_FRAC = 0.998
INDEX_KEYS = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count", "float_format"]


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def read_lines(path: Path) -> list[str]:
    raw = path.read_bytes()
    if path.name.endswith(".gz"):
        raw = gzip.decompress(raw)
    text = raw.decode("utf-8")
    lines = text.replace("\r\n", "\n").split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return lines


def epoch(ts: str) -> int:
    # 'YYYY-MM-DD HH:MM:SS' parsed by slicing, independent of the build's fromisoformat
    if len(ts) != 19 or ts[4] != "-" or ts[7] != "-" or ts[10] not in " T" or ts[13] != ":" or ts[16] != ":":
        fail(f"timestamp layout {ts!r}")
    d = dt.datetime(int(ts[0:4]), int(ts[5:7]), int(ts[8:10]), int(ts[11:13]), int(ts[14:16]), int(ts[17:19]),
                    tzinfo=dt.timezone.utc)
    return int(d.timestamp())


def first_epoch(path: Path) -> int:
    opener = gzip.open if path.name.endswith(".gz") else open
    with opener(path, "rb") as f:
        f.readline()
        line = f.readline().decode("utf-8")
    return epoch(line.split(",", 1)[0].strip())


def derive(path: Path, tags: list[str], cutoff, emitted: dict) -> dict:
    lines = read_lines(path)
    header = [h.strip().lstrip("\ufeff") for h in lines[0].split(",")]
    if header[0] not in ("time", "timestamp"):
        fail(f"{path}: header starts with {header[0]!r}")
    cols = {}
    for t in tags:
        if header.count(t) != 1:
            fail(f"{path}: tag {t} count {header.count(t)}")
        cols[t] = header.index(t)
    out = {t: bytearray() for t in tags}
    prev = None
    first = last = None
    skipped = 0
    for n, line in enumerate(lines[1:], start=2):
        parts = line.split(",")
        if len(parts) != len(header):
            fail(f"{path}:{n}: {len(parts)} fields vs {len(header)}")
        e = epoch(parts[0].strip())
        if prev is not None and e - prev != 1:
            fail(f"{path}:{n}: cadence step {e - prev} s")
        prev = e
        packed = {}
        for t, i in cols.items():
            s = parts[i].strip()
            if s == "":
                fail(f"{path}:{n}: blank {t}")
            x = float(s)
            if not math.isfinite(x):
                fail(f"{path}:{n}: non-finite {t}")
            packed[t] = struct.pack("<f", x)
        if cutoff is not None and e <= cutoff:
            if first is not None:
                fail(f"{path}:{n}: overlap row after emitted rows")
            for t, b in packed.items():
                if emitted.get((t, e)) != b:
                    fail(f"{path}:{n}: overlap row at epoch {e} {t} not bit-identical to emitted value")
            skipped += 1
            continue
        if first is None:
            first = parts[0].strip()
        last = parts[0].strip()
        for t, b in packed.items():
            out[t] += b
            emitted[(t, e)] = b
    nrows = len(lines) - 1 - skipped
    if nrows < MIN_VALUES:
        fail(f"{path}: only {nrows} emitted rows")
    res = {}
    for t, b in out.items():
        b = bytes(b)
        res[t] = (b, nrows, collections.Counter(struct.unpack(f"<{nrows}f", b)))
    return {"tags": res, "skipped": skipped, "first": first, "last": last, "last_epoch": prev}


def lattice_fraction(counts: collections.Counter) -> float:
    on = sum(c for x, c in counts.items() if abs(x - round(x / LATTICE_STEP) * LATTICE_STEP) <= LATTICE_TOL)
    return on / sum(counts.values())


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--sources", required=True)
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args()
    root = Path(args.data_root)
    manifest = tomllib.loads(Path(args.manifest).read_text())
    if manifest["dataset_id"] != DATASET_ID:
        fail("manifest dataset_id")
    mseries = {s["id"]: s for s in manifest["series"]}
    if set(mseries) != set(TAG_OF):
        fail(f"manifest series {sorted(mseries)}")

    index = [json.loads(l) for l in (root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines() if l]
    by_path = {}
    for r in index:
        for k in INDEX_KEYS:
            if k not in r:
                fail(f"index row missing {k}: {r.get('sample_path')}")
        if (r["dataset_id"], r["numeric_kind"], r["bit_width"], r["endianness"], r["element_size_bytes"],
                r["float_format"]) != (DATASET_ID, "float", 32, "little", 4, "ieee754"):
            fail(f"index typing {r['sample_path']}")
        if r["sample_path"] in by_path:
            fail(f"duplicate index path {r['sample_path']}")
        by_path[r["sample_path"]] = r

    with open(args.sources, newline="") as f:
        sources = [s for s in csv.DictReader(f, delimiter="\t") if s["version"] != "license"]
    expected_paths = set()
    dropped = 0
    seen_hashes = {}
    for src in sources:
        path = root / "downloads" / DATASET_ID / src["path"]
        if path.stat().st_size != int(src["size_bytes"]):
            fail(f"source size {src['path']}")
        src["_first"] = first_epoch(path)
    ordered = []
    for v in dict.fromkeys(s["version"] for s in sources):
        ordered += sorted((s for s in sources if s["version"] == v), key=lambda s: s["_first"])
    emitted_by_version = collections.defaultdict(dict)
    cutoff_by_version = {}
    intervals = collections.defaultdict(list)
    skipped_total = 0
    for src in ordered:
        path = root / "downloads" / DATASET_ID / src["path"]
        tags = src["series"].split(",")
        v = src["version"]
        full = derive(path, tags, cutoff_by_version.get(v), emitted_by_version[v])
        cutoff_by_version[v] = max(cutoff_by_version.get(v, full["last_epoch"]), full["last_epoch"])
        skipped_total += full["skipped"]
        if full["skipped"]:
            print(f"overlap {src['path']}: skipped {full['skipped']} bit-identical rows, first emitted {full['first']}")
        derived = full["tags"]
        name = Path(src["path"]).name
        for suf in (".csv.gz", ".csv"):
            if name.endswith(suf):
                name = name[: -len(suf)]
        stem = f"hai{src['version'].replace('.', '')}_{name.replace('-', '_')}"
        for sid, tag in TAG_OF.items():
            if tag not in tags:
                continue
            payload, nrows, counts = derived[tag]
            sp = f"samples/{DATASET_ID}/{sid}/{stem}.bin"
            mode_frac = counts.most_common(1)[0][1] / nrows
            if mode_frac >= FILL_MAX:
                if sp in by_path or (root / sp).exists():
                    fail(f"{sp} should have been dropped (fill {mode_frac:.3f})")
                dropped += 1
                print(f"dropped-ok {sp} fill={mode_frac:.4f}")
                continue
            expected_paths.add(sp)
            r = by_path.get(sp)
            if r is None:
                fail(f"missing index row {sp}")
            actual = (root / sp).read_bytes()
            if actual != payload:
                fail(f"{sp}: bytes differ from re-derivation")
            if r["value_count"] != nrows or r["sample_size_bytes"] != 4 * nrows or len(actual) != 4 * nrows:
                fail(f"{sp}: counts")
            if len(counts) < 2:
                fail(f"{sp}: constant")
            if r["min"] != min(counts) or r["max"] != max(counts):
                fail(f"{sp}: min/max {r['min']},{r['max']} vs {min(counts)},{max(counts)}")
            if r.get("skipped_overlap_rows") != full["skipped"]:
                fail(f"{sp}: skipped_overlap_rows {r.get('skipped_overlap_rows')} vs {full['skipped']}")
            if r.get("first_timestamp") != full["first"] or r.get("last_timestamp") != full["last"]:
                fail(f"{sp}: first/last timestamp {r.get('first_timestamp')}..{r.get('last_timestamp')}")
            intervals[sid].append((epoch(full["first"]), epoch(full["last"]), sp))
            extra = ""
            if tag == LATTICE_TAG:
                frac = lattice_fraction(counts)
                if frac < LATTICE_MIN_FRAC:
                    fail(f"{sp}: only {frac:.5f} of values on the 500/27648 lattice")
                extra = f" lattice27648={frac:.5f}"
            h = hashlib.sha256(actual).hexdigest()
            if r.get("sha256") != h:
                fail(f"{sp}: sha256")
            if h in seen_hashes:
                fail(f"{sp}: duplicate of {seen_hashes[h]}")
            seen_hashes[h] = sp
            print(f"ok {sp} values={nrows} distinct={len(counts)} fill={mode_frac:.4f}{extra}")
    for sid, ivs in intervals.items():
        ivs.sort()
        for (a0, a1, ap), (b0, b1, bp) in zip(ivs, ivs[1:]):
            if b0 <= a1:
                fail(f"{sid}: timestamps of {bp} overlap {ap}")
    if set(by_path) != expected_paths:
        fail(f"index/expected mismatch: extra={sorted(set(by_path) - expected_paths)}")
    for sid in TAG_OF:
        files = sorted(p.name for p in (root / "samples" / DATASET_ID / sid).iterdir())
        want = sorted(Path(p).name for p in expected_paths if f"/{sid}/" in p)
        if files != want:
            fail(f"{sid}: stray or missing sample files")
        rows = [r for r in index if r["series_id"] == sid]
        cnt, size = len(rows), sum(r["sample_size_bytes"] for r in rows)
        m = mseries[sid]
        if m["sample_count"] != cnt or m["total_size_bytes"] != size:
            fail(f"{sid}: manifest says {m['sample_count']}/{m['total_size_bytes']}, realized {cnt}/{size}")
        if cnt == 0:
            fail(f"{sid}: no samples")
        print(f"series {sid} samples={cnt} bytes={size}")
    print(f"verify ok samples={len(index)} dropped={dropped} skipped_overlap_rows={skipped_total}")


if __name__ == "__main__":
    main()
