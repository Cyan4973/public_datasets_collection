#!/usr/bin/env python3
"""VitalDB Orchestra/RFTN20_RATE per-case track decoding (pure stdlib).

Subcommands:
  check-downloads  validate the stored trks snapshot and per-case objects
  build            emit one float32 sample per surgical case plus the index
  selftest         exercise the parser and policy on synthetic tracks

Policy (shared with verify_rftn20.py, which re-implements it independently):
  * body: gzip; decompressed text is strict ASCII CSV, header exactly
    "Time,Orchestra/RFTN20_RATE"; rows end in CRLF or LF; every data row has
    exactly two fields; Time must parse as a finite float.
  * a data row identical (Time token and value token) to the row immediately
    before it is an export duplicate of the same reading; it is skipped and
    counted as duplicate_rows.
  * value field "" -> blank row, skipped and counted.
  * value token that parses as a finite float >= 0 -> kept, in stored row
    order, packed as little-endian IEEE-754 binary32. The build FAILS if any
    kept value does not round-trip exactly through binary32 (no widening, no
    silent rounding).
  * any other token (unparsable, NaN/inf, negative) -> invalid, skipped and
    counted. The build fails when invalid rows exceed 0.1% of non-blank rows
    in the whole population.
  * zeros (pump idle / stopped) are kept in place; time gaps are not filled
    and Time is not emitted.
  * a case is emitted only if it keeps >= 1,000 values, its zero share is
    <= 0.5 and it has at least two distinct values; otherwise it is dropped
    with a recorded reason. A case whose emitted bytes equal those of an
    earlier (lower caseid) kept case is dropped as
    duplicate_payload_of_earlier_case.
"""

from __future__ import annotations

import argparse
import collections
import gzip
import hashlib
import json
import math
import os
import struct
import sys
from pathlib import Path

DATASET_ID = "vitaldb_orchestra_rftn20_infusion_rate_f32"
SERIES_ID = "orchestra_rftn20_rate_ml_per_h_f32"
TNAME = "Orchestra/RFTN20_RATE"
HEADER = "Time,Orchestra/RFTN20_RATE"
NATURAL_RECORD_KIND = "vitaldb_surgical_case_orchestra_rftn20_rate_track"
MIN_VALUES = 1000
MAX_ZERO_SHARE = 0.5
MAX_INVALID_FRACTION = 0.001
SOURCES_HEADER = ["caseid", "tid", "size_bytes", "md5"]


def f32(x: float) -> float:
    return struct.unpack("<f", struct.pack("<f", x))[0]


def read_sources(path: Path) -> list[dict]:
    rows = []
    with path.open(encoding="ascii") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        if header != SOURCES_HEADER:
            raise SystemExit(f"unexpected sources header {header}")
        for line in fh:
            parts = line.rstrip("\n").split("\t")
            if len(parts) != 4:
                raise SystemExit(f"bad sources row {line!r}")
            rows.append({"caseid": int(parts[0]), "tid": parts[1], "size_bytes": int(parts[2]), "md5": parts[3]})
    ids = [r["caseid"] for r in rows]
    if ids != sorted(set(ids)):
        raise SystemExit("sources.tsv case ids must be unique and ascending")
    return rows


def track_name(caseid: int, tid: str) -> str:
    return f"{caseid:04d}_{tid}.csv.gz"


class NotF32Exact(Exception):
    pass


def parse_track(text: str) -> dict:
    """Decode one decompressed track CSV under the documented policy."""
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    lines = [ln[:-1] if ln.endswith("\r") else ln for ln in lines]
    if not lines or lines[0] != HEADER:
        raise ValueError(f"bad header {lines[0][:80] if lines else ''!r}")
    values: list[float] = []
    times: list[float] = []
    blank = invalid = duplicate = 0
    invalid_examples: list[str] = []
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
        try:
            v = float(token)
        except ValueError:
            v = math.nan
        if not math.isfinite(v) or v < 0:
            invalid += 1
            if len(invalid_examples) < 5:
                invalid_examples.append(token[:20])
            continue
        if f32(v) != v:
            raise NotF32Exact(f"line {number}: value {token!r} is not exactly representable as float32")
        values.append(v)
        times.append(t)
    nonmono = sum(1 for a, b in zip(times, times[1:]) if b <= a)
    dts = sorted(b - a for a, b in zip(times, times[1:]))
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
        "median_dt": dts[len(dts) // 2] if dts else None,
    }


def pack_f32(values: list[float]) -> bytes:
    return struct.pack(f"<{len(values)}f", *values)


def summarize(values: list[float]) -> dict:
    """Statistics computed on the stored float32 values."""
    n = len(values)
    if n == 0:
        return {"n": 0, "distinct": 0, "zero_count": 0, "zero_share": 0.0, "mode_value": None, "mode_share": 0.0, "min": None, "max": None, "changes": 0}
    stored = struct.unpack(f"<{n}f", pack_f32(values))
    counts = collections.Counter(stored)
    mode_value, mode_count = min(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    return {
        "n": n,
        "distinct": len(counts),
        "zero_count": counts.get(0.0, 0),
        "zero_share": counts.get(0.0, 0) / n,
        "mode_value": mode_value,
        "mode_share": mode_count / n,
        "min": min(stored),
        "max": max(stored),
        "changes": sum(1 for a, b in zip(stored, stored[1:]) if a != b),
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


def percentile(sorted_values: list, q: float):
    if not sorted_values:
        return 0.0
    k = min(len(sorted_values) - 1, max(0, int(round(q * (len(sorted_values) - 1)))))
    return sorted_values[k]


def cadence_bucket(median_dt: float | None) -> str:
    if median_dt is None:
        return "none"
    if median_dt < 1.5:
        return "le_1.5s"
    if median_dt < 5.0:
        return "1.5_5s"
    return "ge_5s"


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
        if len(raw) != r["size_bytes"] or hashlib.md5(raw).hexdigest() != r["md5"]:
            raise SystemExit(f"case {r['caseid']}: stored object does not match pin; re-run download.sh")
        try:
            parsed = parse_track(gzip.decompress(raw).decode("ascii"))
        except NotF32Exact as exc:
            raise SystemExit(f"case {r['caseid']}: {exc}")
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
        payload = pack_f32(parsed["values"])
        digest = hashlib.sha256(payload).hexdigest()
        if digest in seen_payloads:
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
            "numeric_kind": "float",
            "bit_width": 32,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 4,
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
            "value_changes": s["changes"],
            "mode_value": s["mode_value"],
            "mode_share": round(s["mode_share"], 6),
            "time_first_s": parsed["time_first"],
            "time_last_s": parsed["time_last"],
            "median_dt_s": parsed["median_dt"],
            "time_nonincreasing_steps": parsed["time_nonincreasing_steps"],
        })
    nonblank = tot["rows"] - tot["blank_rows"] - tot["duplicate_rows"]
    if nonblank == 0 or tot["invalid_rows"] > MAX_INVALID_FRACTION * nonblank:
        raise SystemExit(f"invalid rows {tot['invalid_rows']} exceed {MAX_INVALID_FRACTION:.1%} of {nonblank} non-blank rows; examples {invalid_examples.most_common(5)}")
    if not rows_out:
        raise SystemExit("no samples emitted")
    tmp = index_path.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        for row in rows_out:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(tmp, index_path)

    counts = sorted(row["value_count"] for row in rows_out)
    modes = sorted(row["mode_share"] for row in rows_out)
    zeros = sorted(row["zero_count"] / row["value_count"] for row in rows_out)
    distinct = sorted(row["distinct_values"] for row in rows_out)
    change = sorted(row["value_changes"] / row["value_count"] for row in rows_out)
    kept_values = tot["kept_values"]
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
        "values": kept_values,
        "bytes": 4 * kept_values,
        "value_count_min": counts[0],
        "value_count_median": percentile(counts, 0.5),
        "value_count_max": counts[-1],
        "zero_share_median": round(percentile(zeros, 0.5), 6),
        "zero_share_population": round(sum(row["zero_count"] for row in rows_out) / kept_values, 6),
        "mode_share_median": percentile(modes, 0.5),
        "mode_share_p95": percentile(modes, 0.95),
        "mode_share_max": modes[-1],
        "change_fraction_median": round(percentile(change, 0.5), 6),
        "distinct_values_median": percentile(distinct, 0.5),
        "global_min": min(row["min"] for row in rows_out),
        "global_max": max(row["max"] for row in rows_out),
        "cadence_buckets_by_median_dt": dict(collections.Counter(cadence_bucket(row["median_dt_s"]) for row in rows_out)),
        "samples_with_time_nonincreasing_steps": sum(1 for row in rows_out if row["time_nonincreasing_steps"]),
        "aggregate_sha256_of_sample_sha256": agg.hexdigest(),
    }
    stats_path.write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in stats.items() if k != "dropped_case_ids"}, sort_keys=True))


def cmd_selftest(_: argparse.Namespace) -> None:
    good = (
        "Time,Orchestra/RFTN20_RATE\r\n1.5,0.0\r\n2.5,21.41900062561035\r\n3.5,\r\n"
        "4.5,766.4559936523438\r\n5.5,nan\r\n6.5,-1.0\r\n7.5,abc\r\n8.5,400.0\r\n"
    )
    p = parse_track(good)
    assert p["values"] == [0.0, 21.41900062561035, 766.4559936523438, 400.0], p["values"]
    assert p["blank"] == 1 and p["invalid"] == 3 and p["rows"] == 8, p
    assert parse_track(good.replace("\r\n", "\n"))["values"] == p["values"]
    blob = pack_f32(p["values"])
    assert len(blob) == 16 and blob[4:8] == struct.pack("<f", 21.419), blob
    assert blob[:4] == b"\x00\x00\x00\x00" and blob[12:16] == bytes.fromhex("0000c843"), blob.hex()
    d = parse_track("Time,Orchestra/RFTN20_RATE\n1.5,3.0\n1.5,3.0\n2.5,3.0\n2.5,0.0\n3.5,0.0\n3.5,0.0\n3.5,0.0\n4.5,\n4.5,\n")
    assert d["values"] == [3.0, 3.0, 0.0, 0.0] and d["duplicate"] == 4 and d["blank"] == 1, d
    assert d["time_nonincreasing_steps"] == 1, d
    try:
        parse_track("Time,Orchestra/RFTN20_RATE\n1.0,21.419\n")  # decimal 21.419 is not a binary32 value
    except NotF32Exact:
        pass
    else:
        raise AssertionError("accepted a non-float32-exact value")
    for bad in ("Time,Orchestra/RFTN50_RATE\n1,2\n", "Time,Orchestra/RFTN20_RATE\n1,2,3\n", "<?xml version", "Time,Orchestra/RFTN20_RATE\nx,2\n"):
        try:
            parse_track(bad)
        except ValueError:
            continue
        raise AssertionError(f"accepted bad input {bad!r}")
    s = summarize([0.0] * 600 + [30.0] * 500)
    assert drop_reason(s) == "zero_share_gt_0.5", s
    assert drop_reason(summarize([30.0] * 998 + [31.0])) == "short_lt_1000_values"
    assert drop_reason(summarize([30.0] * 1000)) == "constant"
    ok = summarize([21.41900062561035, 0.0] * 600)
    assert drop_reason(ok) is None and ok["mode_value"] == 0.0 and ok["mode_share"] == 0.5 and ok["changes"] == 1199, ok
    assert ok["max"] == 21.41900062561035 and ok["min"] == 0.0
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
