#!/usr/bin/env python3
"""VitalDB Solar8000/ETCO2 per-case track decoding (pure stdlib).

Subcommands:
  check-downloads  validate the stored trks snapshot and per-case objects
  build            emit one uint8 sample per surgical case plus the index
  selftest         exercise the parser and policy on synthetic tracks

Policy (shared with verify_etco2.py, which re-implements it independently):
  * body: gzip; decompressed text is strict ASCII CSV, header exactly
    "Time,Solar8000/ETCO2"; LF line ends (a trailing CR is tolerated);
    every data row has exactly two fields; Time must parse as a finite float.
  * value field "" -> blank row, skipped and counted.
  * value field matching [0-9]+ with int <= 255 -> kept, in stored row order.
  * any other value token -> invalid, skipped and counted. The build fails
    when invalid rows exceed 0.1% of non-blank rows in the whole population.
  * a data row identical (Time token and value token) to the row immediately
    before it is an export duplicate of the same reading (same millisecond
    timestamp on a ~2 s cadence); it is skipped and counted as
    duplicate_rows. The full download has 63,596 such rows in 1,282 cases and
    no other non-increasing time steps.
  * zeros (monitor disconnection / apnoea) are kept in place; time gaps are
    not filled and Time is not emitted.
  * a case is emitted only if it keeps >= 1,000 values, its zero share is
    <= 0.5 and it has at least two distinct values; otherwise it is dropped
    with a recorded reason. A case whose emitted bytes equal those of an
    earlier (lower caseid) kept case is dropped as
    duplicate_payload_of_earlier_case (one case, 5327 = 1773 with a
    shifted time axis).
"""

from __future__ import annotations

import argparse
import collections
import gzip
import hashlib
import json
import math
import os
import re
import sys
from array import array
from pathlib import Path

DATASET_ID = "vitaldb_solar8000_etco2_mmhg_u8"
SERIES_ID = "solar8000_etco2_mmhg_u8"
TNAME = "Solar8000/ETCO2"
HEADER = "Time,Solar8000/ETCO2"
NATURAL_RECORD_KIND = "vitaldb_surgical_case_solar8000_etco2_track"
MIN_VALUES = 1000
MAX_ZERO_SHARE = 0.5
MAX_INVALID_FRACTION = 0.001
INT_RE = re.compile(r"[0-9]+\Z")


def read_sources(path: Path) -> list[dict]:
    rows = []
    with path.open(encoding="ascii") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        if header != ["caseid", "tid", "size_bytes", "md5", "sha256"]:
            raise SystemExit(f"unexpected sources header {header}")
        for line in fh:
            parts = line.rstrip("\n").split("\t")
            if len(parts) != 5:
                raise SystemExit(f"bad sources row {line!r}")
            rows.append({"caseid": int(parts[0]), "tid": parts[1], "size_bytes": int(parts[2]), "md5": parts[3], "sha256": parts[4]})
    ids = [r["caseid"] for r in rows]
    if ids != sorted(set(ids)):
        raise SystemExit("sources.tsv case ids must be unique and ascending")
    return rows


def track_name(caseid: int, tid: str) -> str:
    return f"{caseid:04d}_{tid}.csv.gz"


def parse_track(text: str) -> dict:
    """Decode one decompressed track CSV under the documented policy."""
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    lines = [ln[:-1] if ln.endswith("\r") else ln for ln in lines]
    if not lines or lines[0] != HEADER:
        raise ValueError(f"bad header {lines[0][:80] if lines else ''!r}")
    values = array("B")
    blank = invalid = duplicate = 0
    invalid_examples: list[str] = []
    times: list[float] = []
    prev_line = None
    for number, line in enumerate(lines[1:], 2):
        if line == prev_line:
            duplicate += 1
            continue
        prev_line = line
        fields = line.split(",")
        if len(fields) != 2:
            raise ValueError(f"line {number}: expected 2 fields, got {len(fields)}")
        t = float(fields[0])
        if not math.isfinite(t):
            raise ValueError(f"line {number}: non-finite time")
        token = fields[1].strip()
        if token == "":
            blank += 1
            continue
        if INT_RE.match(token) and int(token) <= 255:
            values.append(int(token))
            times.append(t)
        else:
            invalid += 1
            if len(invalid_examples) < 5:
                invalid_examples.append(token[:20])
    nonmono = sum(1 for a, b in zip(times, times[1:]) if b <= a)
    return {
        "rows": len(lines) - 1,
        "values": values,
        "blank": blank,
        "invalid": invalid,
        "duplicate": duplicate,
        "invalid_examples": invalid_examples,
        "time_first": times[0] if times else None,
        "time_last": times[-1] if times else None,
        "time_nonincreasing_steps": nonmono,
    }


def summarize(values: array) -> dict:
    counts = collections.Counter(values)
    n = len(values)
    if n == 0:
        return {"n": 0, "distinct": 0, "zero_share": 0.0, "mode_value": None, "mode_share": 0.0, "min": None, "max": None}
    mode_value, mode_count = min(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    return {
        "n": n,
        "distinct": len(counts),
        "zero_count": counts.get(0, 0),
        "zero_share": counts.get(0, 0) / n,
        "mode_value": mode_value,
        "mode_share": mode_count / n,
        "min": min(counts),
        "max": max(counts),
    }


def drop_reason(summary: dict) -> str | None:
    if summary["n"] < MIN_VALUES:
        return "short_lt_1000_values"
    if summary["zero_share"] > MAX_ZERO_SHARE:
        return "zero_share_gt_0.5"
    if summary["distinct"] < 2:
        return "constant"
    return None


def cmd_check_downloads(args: argparse.Namespace) -> None:
    sources = read_sources(Path(args.sources))
    trks_raw = gzip.decompress(Path(args.trks).read_bytes()).decode("ascii")
    trks_lines = trks_raw.replace("\r\n", "\n").rstrip("\n").split("\n")
    if trks_lines[0] != "caseid,tname,tid":
        raise SystemExit(f"bad trks header {trks_lines[0]!r}")
    selected = []
    for line in trks_lines[1:]:
        caseid, tname, tid = line.split(",")
        if tname == TNAME:
            selected.append((int(caseid), tid))
    selected.sort()
    pinned = [(r["caseid"], r["tid"]) for r in sources]
    if selected != pinned:
        raise SystemExit(f"trks selection ({len(selected)}) does not match sources.tsv ({len(pinned)})")
    if len(sources) != args.expected_tracks:
        raise SystemExit(f"expected {args.expected_tracks} tracks, sources has {len(sources)}")
    total = 0
    track_dir = Path(args.track_dir)
    ledger_rows = []
    for r in sources:
        path = track_dir / track_name(r["caseid"], r["tid"])
        raw = path.read_bytes()
        if len(raw) != r["size_bytes"]:
            raise SystemExit(f"case {r['caseid']}: size {len(raw)} != {r['size_bytes']}")
        if hashlib.md5(raw).hexdigest() != r["md5"]:
            raise SystemExit(f"case {r['caseid']}: md5 mismatch")
        if hashlib.sha256(raw).hexdigest() != r["sha256"]:
            raise SystemExit(f"case {r['caseid']}: sha256 mismatch")
        if raw[:2] != b"\x1f\x8b":
            raise SystemExit(f"case {r['caseid']}: not gzip (starts {raw[:40]!r})")
        text = gzip.decompress(raw).decode("ascii")
        first = text.split("\n", 1)[0].rstrip("\r")
        if first != HEADER:
            raise SystemExit(f"case {r['caseid']}: header {first[:80]!r}")
        total += len(raw)
        ledger_rows.append(f"{r['caseid']}\t{r['tid']}\t{len(raw)}\t{r['md5']}\t{hashlib.sha256(raw).hexdigest()}\t{len(text)}")
    if total != args.expected_bytes:
        raise SystemExit(f"track bytes {total} != expected {args.expected_bytes}")
    ledger = Path(args.ledger)
    tmp = ledger.with_suffix(".tmp")
    tmp.write_text("caseid\ttid\tsize_bytes\tmd5\tsha256\tdecompressed_bytes\n" + "\n".join(ledger_rows) + "\n", encoding="ascii")
    os.replace(tmp, ledger)
    print(f"check-downloads ok tracks={len(sources)} bytes={total} ledger={ledger}")


def percentile(sorted_values: list[float], q: float) -> float:
    if not sorted_values:
        return 0.0
    k = min(len(sorted_values) - 1, max(0, int(round(q * (len(sorted_values) - 1)))))
    return sorted_values[k]


def cmd_build(args: argparse.Namespace) -> None:
    data_root = Path(args.data_root)
    sources = read_sources(Path(args.sources))
    track_dir = Path(args.track_dir)
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    out_dir.mkdir(parents=True, exist_ok=True)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.bin"):
        stale.unlink()

    rows_out = []
    drops = collections.Counter()
    dropped_cases = collections.defaultdict(list)
    tot = collections.Counter()
    invalid_examples = collections.Counter()
    agg = hashlib.sha256()
    seen_payloads: dict[str, int] = {}
    for r in sources:
        raw = (track_dir / track_name(r["caseid"], r["tid"])).read_bytes()
        if len(raw) != r["size_bytes"] or hashlib.sha256(raw).hexdigest() != r["sha256"]:
            raise SystemExit(f"case {r['caseid']}: stored object does not match pin; re-run download.sh")
        parsed = parse_track(gzip.decompress(raw).decode("ascii"))
        tot["cases"] += 1
        tot["rows"] += parsed["rows"]
        tot["blank_rows"] += parsed["blank"]
        tot["duplicate_rows"] += parsed["duplicate"]
        tot["invalid_rows"] += parsed["invalid"]
        for ex in parsed["invalid_examples"]:
            invalid_examples[ex] += 1
        s = summarize(parsed["values"])
        reason = drop_reason(s)
        if reason:
            drops[reason] += 1
            dropped_cases[reason].append(r["caseid"])
            tot["dropped_values"] += s["n"]
            continue
        payload = parsed["values"].tobytes()
        digest = hashlib.sha256(payload).hexdigest()
        if digest in seen_payloads:
            # Same value sequence as an earlier kept case (provider duplicate
            # recording with a shifted time axis): keep the lower caseid only.
            drops["duplicate_payload_of_earlier_case"] += 1
            dropped_cases["duplicate_payload_of_earlier_case"].append(r["caseid"])
            tot["dropped_values"] += s["n"]
            continue
        seen_payloads[digest] = r["caseid"]
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/case_{r['caseid']:04d}.bin"
        (data_root / rel).write_bytes(payload)
        agg.update(digest.encode("ascii"))
        tot["kept_values"] += s["n"]
        rows_out.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "role": "primary",
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(payload),
            "value_count": s["n"],
            "natural_record_kind": NATURAL_RECORD_KIND,
            "sample_sha256": digest,
            "source_caseid": r["caseid"],
            "source_tid": r["tid"],
            "source_rows": parsed["rows"],
            "blank_rows": parsed["blank"],
            "duplicate_rows": parsed["duplicate"],
            "invalid_rows": parsed["invalid"],
            "min": s["min"],
            "max": s["max"],
            "distinct_values": s["distinct"],
            "zero_count": s["zero_count"],
            "mode_value": s["mode_value"],
            "mode_share": round(s["mode_share"], 6),
            "time_first_s": parsed["time_first"],
            "time_last_s": parsed["time_last"],
            "time_nonincreasing_steps": parsed["time_nonincreasing_steps"],
        })
    nonblank = tot["rows"] - tot["blank_rows"] - tot["duplicate_rows"]
    if nonblank == 0 or tot["invalid_rows"] > MAX_INVALID_FRACTION * nonblank:
        raise SystemExit(f"invalid rows {tot['invalid_rows']} exceed {MAX_INVALID_FRACTION:.1%} of {nonblank} non-blank rows; examples {invalid_examples.most_common(5)}")
    tmp = index_path.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        for row in rows_out:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(tmp, index_path)

    counts = sorted(row["value_count"] for row in rows_out)
    modes = sorted(row["mode_share"] for row in rows_out)
    distinct = sorted(row["distinct_values"] for row in rows_out)
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "policy": {"min_values": MIN_VALUES, "max_zero_share": MAX_ZERO_SHARE, "max_invalid_fraction": MAX_INVALID_FRACTION},
        "source_cases": tot["cases"],
        "source_rows": tot["rows"],
        "blank_rows_skipped": tot["blank_rows"],
        "duplicate_rows_skipped": tot["duplicate_rows"],
        "samples_with_duplicate_rows": sum(1 for row in rows_out if row["duplicate_rows"]),
        "invalid_rows_skipped": tot["invalid_rows"],
        "invalid_examples": invalid_examples.most_common(10),
        "dropped_cases": dict(drops),
        "dropped_case_ids": {k: v for k, v in dropped_cases.items()},
        "dropped_values": tot["dropped_values"],
        "samples": len(rows_out),
        "values": tot["kept_values"],
        "bytes": tot["kept_values"],
        "value_count_min": counts[0] if counts else 0,
        "value_count_median": percentile(counts, 0.5),
        "value_count_max": counts[-1] if counts else 0,
        "mode_share_median": percentile(modes, 0.5),
        "mode_share_p95": percentile(modes, 0.95),
        "mode_share_max": modes[-1] if modes else 0,
        "samples_mode_share_gt_0.35": sum(1 for m in modes if m > 0.35),
        "samples_mode_share_gt_0.5": sum(1 for m in modes if m > 0.5),
        "distinct_values_median": percentile(distinct, 0.5),
        "global_min": min(row["min"] for row in rows_out) if rows_out else None,
        "global_max": max(row["max"] for row in rows_out) if rows_out else None,
        "samples_with_time_nonincreasing_steps": sum(1 for row in rows_out if row["time_nonincreasing_steps"]),
        "aggregate_sha256_of_sample_sha256": agg.hexdigest(),
    }
    stats_path.write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in stats.items() if k != "dropped_case_ids"}, sort_keys=True))


def cmd_selftest(_: argparse.Namespace) -> None:
    good = "Time,Solar8000/ETCO2\n1.5,30\n3.5,0\n5.5,\n7.5,255\n9.5,33.5\n11.5,256\n13.5,nan\n15.5,-1\n"
    p = parse_track(good)
    assert list(p["values"]) == [30, 0, 255], list(p["values"])
    assert p["blank"] == 1 and p["invalid"] == 4 and p["rows"] == 8, p
    assert parse_track(good.replace("\n", "\r\n"))["values"] == p["values"]
    d = parse_track("Time,Solar8000/ETCO2\n1.5,30\n1.5,30\n3.5,30\n3.5,0\n5.5,0\n5.5,0\n5.5,0\n7.5,\n7.5,\n")
    assert list(d["values"]) == [30, 30, 0, 0] and d["duplicate"] == 4 and d["blank"] == 1, d
    assert d["time_nonincreasing_steps"] == 1, d
    for bad in ("Time,Primus/ETCO2\n1,2\n", "Time,Solar8000/ETCO2\n1,2,3\n", "<?xml version", "Time,Solar8000/ETCO2\nx,2\n"):
        try:
            parse_track(bad)
        except ValueError:
            continue
        raise AssertionError(f"accepted bad input {bad!r}")
    s = summarize(array("B", [0] * 600 + [30] * 500))
    assert drop_reason(s) == "zero_share_gt_0.5", s
    assert drop_reason(summarize(array("B", [30] * 998 + [31]))) == "short_lt_1000_values"
    assert drop_reason(summarize(array("B", [30] * 1000))) == "constant"
    ok = summarize(array("B", [30, 31] * 600))
    assert drop_reason(ok) is None and ok["mode_value"] == 30 and ok["mode_share"] == 0.5
    blob = gzip.compress(good.encode())
    assert parse_track(gzip.decompress(blob).decode("ascii"))["values"] == p["values"]
    print("selftest ok")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check-downloads")
    c.add_argument("--sources", required=True)
    c.add_argument("--trks", required=True)
    c.add_argument("--track-dir", required=True)
    c.add_argument("--ledger", required=True)
    c.add_argument("--expected-tracks", type=int, required=True)
    c.add_argument("--expected-bytes", type=int, required=True)
    b = sub.add_parser("build")
    b.add_argument("--sources", required=True)
    b.add_argument("--track-dir", required=True)
    b.add_argument("--data-root", required=True)
    sub.add_parser("selftest")
    args = ap.parse_args()
    {"check-downloads": cmd_check_downloads, "build": cmd_build, "selftest": cmd_selftest}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
