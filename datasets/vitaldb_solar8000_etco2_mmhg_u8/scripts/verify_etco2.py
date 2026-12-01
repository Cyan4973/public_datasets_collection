#!/usr/bin/env python3
"""Independent verifier for vitaldb_solar8000_etco2_mmhg_u8.

Re-decodes every pinned source object with its own parser (csv module,
explicit token checks) and re-applies the documented policy:
a row equal to the immediately preceding row (same Time and value tokens)
skipped and counted as a duplicate, blank values skipped, tokens other than decimal integers 0..255 skipped and
counted (population cap 0.1% of non-blank rows), cases kept only when they
have >= 1,000 values, zero share <= 0.5 and >= 2 distinct values. Then it
checks that the emitted samples, index rows, stats and manifest agree exactly,
and rejects constant or degenerate outputs.
"""

from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import io
import json
import sys
import tomllib
from pathlib import Path

DATASET_ID = "vitaldb_solar8000_etco2_mmhg_u8"
SERIES_ID = "solar8000_etco2_mmhg_u8"
DIGITS = frozenset("0123456789")


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def decode(raw: bytes, caseid: int) -> tuple[bytes, int, int, int, int, int]:
    if raw[:2] != b"\x1f\x8b":
        fail(f"case {caseid}: source is not gzip")
    text = gzip.decompress(raw).decode("ascii")
    reader = csv.reader(io.StringIO(text, newline=""))
    header = next(reader, None)
    if header != ["Time", "Solar8000/ETCO2"]:
        fail(f"case {caseid}: header {header}")
    out = bytearray()
    rows = blank = invalid = dup = nonmono = 0
    prev = None
    last_kept_t = None
    for rec in reader:
        rows += 1
        if rec == prev:
            dup += 1
            continue
        prev = rec
        if len(rec) != 2:
            fail(f"case {caseid}: row {rows} has {len(rec)} fields")
        t = float(rec[0])
        if t != t or t in (float("inf"), float("-inf")):
            fail(f"case {caseid}: non-finite time")
        tok = rec[1].strip()
        if not tok:
            blank += 1
        elif set(tok) <= DIGITS and int(tok) < 256:
            out.append(int(tok))
            if last_kept_t is not None and not t > last_kept_t:
                nonmono += 1
            last_kept_t = t
        else:
            invalid += 1
    return bytes(out), rows, blank, invalid, dup, nonmono


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sources", required=True)
    ap.add_argument("--track-dir", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args()
    data_root = Path(args.data_root)
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID

    index = {}
    for line in index_path.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if row["dataset_id"] != DATASET_ID or row["series_id"] != SERIES_ID:
            fail(f"foreign index row {row.get('sample_path')}")
        if (row["numeric_kind"], row["bit_width"], row["element_size_bytes"], row["endianness"]) != ("uint", 8, 1, "little"):
            fail(f"bad dtype fields in {row['sample_path']}")
        if row["source_caseid"] in index:
            fail(f"duplicate case {row['source_caseid']}")
        index[row["source_caseid"]] = row
    on_disk = {p.name for p in sample_dir.glob("*")}
    expected_names = {Path(r["sample_path"]).name for r in index.values()}
    if on_disk != expected_names:
        fail(f"sample dir has {len(on_disk - expected_names)} unindexed and {len(expected_names - on_disk)} missing files")

    lines = Path(args.sources).read_text(encoding="ascii").splitlines()
    if lines[0].split("\t") != ["caseid", "tid", "size_bytes", "md5", "sha256"]:
        fail("sources header")
    tot_rows = tot_blank = tot_invalid = tot_dup = 0
    drops: dict[str, int] = {}
    kept = 0
    kept_values = 0
    seen_payloads: dict[str, int] = {}
    agg = hashlib.sha256()
    mode_over = 0
    for line in lines[1:]:
        cs, tid, size, md5, sha = line.split("\t")
        caseid = int(cs)
        raw = (Path(args.track_dir) / f"{caseid:04d}_{tid}.csv.gz").read_bytes()
        if len(raw) != int(size) or hashlib.md5(raw).hexdigest() != md5 or hashlib.sha256(raw).hexdigest() != sha:
            fail(f"case {caseid}: source object does not match pin")
        payload, rows, blank, invalid, dup, nonmono = decode(raw, caseid)
        tot_rows += rows
        tot_dup += dup
        tot_blank += blank
        tot_invalid += invalid
        n = len(payload)
        hist = [0] * 256
        for v in payload:
            hist[v] += 1
        distinct = sum(1 for h in hist if h)
        if n < 1000:
            reason = "short_lt_1000_values"
        elif hist[0] * 2 > n:
            reason = "zero_share_gt_0.5"
        elif distinct < 2:
            reason = "constant"
        else:
            reason = None
        if reason:
            drops[reason] = drops.get(reason, 0) + 1
            if caseid in index:
                fail(f"case {caseid} should be dropped ({reason}) but is indexed")
            continue
        digest = hashlib.sha256(payload).hexdigest()
        if digest in seen_payloads:
            drops["duplicate_payload_of_earlier_case"] = drops.get("duplicate_payload_of_earlier_case", 0) + 1
            if caseid in index:
                fail(f"case {caseid} duplicates case {seen_payloads[digest]} but is indexed")
            continue
        row = index.get(caseid)
        if row is None:
            fail(f"case {caseid} should be emitted but is missing")
        if row["source_tid"] != tid:
            fail(f"case {caseid}: tid mismatch")
        sample = (data_root / row["sample_path"]).read_bytes()
        if sample != payload:
            fail(f"case {caseid}: sample bytes differ from re-derived values")
        if hashlib.sha256(sample).hexdigest() != row["sample_sha256"] or digest != row["sample_sha256"] or row["value_count"] != n or row["sample_size_bytes"] != n:
            fail(f"case {caseid}: index size/hash mismatch")
        seen_payloads[digest] = caseid
        mode_count = max(hist)
        mode_value = hist.index(mode_count)
        if (row["blank_rows"], row["invalid_rows"], row["source_rows"], row["duplicate_rows"], row["time_nonincreasing_steps"]) != (
            blank, invalid, rows, dup, nonmono
        ):
            fail(f"case {caseid}: blank/invalid/duplicate/row/time-step counts disagree with index")
        if (row["min"], row["max"], row["distinct_values"], row["zero_count"], row["mode_value"]) != (
            min(i for i in range(256) if hist[i]), max(i for i in range(256) if hist[i]), distinct, hist[0], mode_value
        ):
            fail(f"case {caseid}: value statistics disagree with index")
        if abs(row["mode_share"] - mode_count / n) > 1e-6:
            fail(f"case {caseid}: mode share disagrees")
        if mode_count / n > 0.35:
            mode_over += 1
        agg.update(digest.encode("ascii"))
        kept += 1
        kept_values += n
    if kept != len(index):
        fail(f"index has {len(index)} rows, re-derived {kept}")
    if tot_invalid > 0.001 * (tot_rows - tot_blank - tot_dup):
        fail(f"invalid rows {tot_invalid} exceed 0.1% cap")
    stats = json.loads(stats_path.read_text(encoding="utf-8"))
    checks = {
        "samples": kept,
        "values": kept_values,
        "source_rows": tot_rows,
        "blank_rows_skipped": tot_blank,
        "duplicate_rows_skipped": tot_dup,
        "invalid_rows_skipped": tot_invalid,
        "dropped_cases": drops,
        "samples_mode_share_gt_0.35": mode_over,
        "aggregate_sha256_of_sample_sha256": agg.hexdigest(),
    }
    for key, value in checks.items():
        if stats.get(key) != value:
            fail(f"stats {key}={stats.get(key)!r} but re-derived {value!r}")
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest series missing")
    if series[0]["sample_count"] != kept or series[0]["total_size_bytes"] != kept_values:
        fail(f"manifest sample_count/total_size_bytes {series[0]['sample_count']}/{series[0]['total_size_bytes']} != realized {kept}/{kept_values}")
    counts = sorted(r["value_count"] for r in index.values())
    median = counts[len(counts) // 2]
    if kept_values < 10000 or median < 1000:
        fail(f"below floor: values={kept_values} median={median}")
    print(json.dumps({"verify": "ok", **{k: v for k, v in checks.items()}, "median_values": median}, sort_keys=True))


if __name__ == "__main__":
    sys.exit(main())
