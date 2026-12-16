#!/usr/bin/env python3
"""Build per-(AnonRegion, UTC day) BlobBytes samples from the Azure Functions
Blob Access Trace 2020 bzip2 CSV.

Parser: bz2.BZ2File streaming + io.TextIOWrapper + csv.reader (handles any
quoting). Every row is validated; BlobBytes (printed as e.g. '1938488.0') must
be a non-negative integer. Rows are grouped by (AnonRegion, Timestamp // 86400000);
inside a group values are stably sorted by Timestamp (ties keep source file
order), because the publisher's file is an export shuffle. Groups below the
access floor, whose modal BlobBytes value covers >= 99% of accesses
(degenerate), or with fewer than 16 distinct BlobBytes values (low alphabet:
control-blob polling) are not emitted. Values are written as raw little-endian uint32,
one file per region-day.
"""
from __future__ import annotations

import argparse
import bz2
import csv
import datetime as dt
import hashlib
import io
import json
import re
from collections import Counter
import sys
from array import array
from pathlib import Path

HEADER = ["Timestamp", "AnonRegion", "AnonUserId", "AnonAppName", "AnonFunctionInvocationId",
          "AnonBlobName", "BlobType", "AnonBlobETag", "BlobBytes", "Read", "Write"]
DAY_MS = 86_400_000
U32_LIMIT = 1 << 32
REGION_RE = re.compile(r"^[0-9a-z]{1,16}$")
BOOLS = {"True": True, "False": False}
SERIES_ID = "blob_bytes_u32"


def parse_bytes(token: str):
    """Return int value, or a string reason for rejection."""
    if token == "":
        return "blank_blob_bytes"
    if token.endswith(".0") and token[:-2].isdigit():
        return int(token[:-2])
    if token.isdigit():
        return int(token)
    try:
        value = float(token)
    except ValueError:
        return "non_numeric_blob_bytes"
    if value != value or value in (float("inf"), float("-inf")):
        return "non_finite_blob_bytes"
    if value < 0:
        return "negative_blob_bytes"
    if value != int(value):
        return "non_integral_blob_bytes"
    return int(value)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset-id", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--source", required=True)
    ap.add_argument("--first-day", type=int, required=True, help="first UTC day number (days since 1970)")
    ap.add_argument("--days", type=int, required=True)
    ap.add_argument("--min-accesses", type=int, required=True)
    ap.add_argument("--max-dropped-fraction", type=float, required=True)
    ap.add_argument("--max-over-u32", type=int, required=True)
    ap.add_argument("--max-mode-share-percent", type=int, required=True,
                    help="skip a group whose modal value covers >= this percent of accesses")
    ap.add_argument("--min-distinct-values", type=int, required=True,
                    help="skip a group with fewer than this many distinct BlobBytes values")
    args = ap.parse_args()

    data_root = Path(args.data_root)
    samples_dir = data_root / "samples" / args.dataset_id / SERIES_ID
    index_path = data_root / "index" / args.dataset_id / "samples.jsonl"
    stats_path = data_root / "filtered" / args.dataset_id / "ingest_stats.json"
    if sys.byteorder != "little":
        raise SystemExit("this builder assumes a little-endian host for array.tobytes()")

    day_lo, day_hi = args.first_day, args.first_day + args.days  # [lo, hi)
    groups: dict[tuple[str, int], array] = {}
    group_ms: dict[tuple[str, int], array] = {}  # ms within the UTC day
    group_rw: dict[tuple[str, int], list[int]] = {}
    counters = {
        "rows_read": 0, "rows_kept": 0,
        "blobtype_comma_rows_rejoined": 0,
        "rows_read_true_write_false": 0, "rows_read_false_write_true": 0,
        "rows_read_and_write_both_true": 0, "rows_read_and_write_both_false": 0,
    }
    dropped: dict[str, int] = {}
    max_value = 0

    def drop(reason: str) -> None:
        dropped[reason] = dropped.get(reason, 0) + 1

    with bz2.BZ2File(args.source, "rb") as raw:
        text = io.TextIOWrapper(raw, encoding="utf-8", newline="")
        reader = csv.reader(text)
        header = next(reader)
        if header != HEADER:
            raise SystemExit(f"unexpected header: {header!r}")
        for row in reader:
            counters["rows_read"] += 1
            if len(row) != 11:
                # BlobType is the only free-text column (MIME types); an
                # unquoted comma inside it would add fields. Rejoin it.
                if len(row) > 11 and row[-2] in BOOLS and row[-1] in BOOLS:
                    row = row[:6] + [",".join(row[6:-4])] + row[-4:]
                    counters["blobtype_comma_rows_rejoined"] += 1
                else:
                    drop("malformed_field_count")
                    continue
            ts_tok, region, bytes_tok, rd, wr = row[0], row[1], row[8], row[9], row[10]
            if not ts_tok.isdigit():
                drop("malformed_timestamp")
                continue
            if not REGION_RE.match(region):
                drop("malformed_region")
                continue
            if rd not in BOOLS or wr not in BOOLS:
                drop("malformed_read_write_flag")
                continue
            ts = int(ts_tok)
            day = ts // DAY_MS
            if not day_lo <= day < day_hi:
                drop("timestamp_outside_window")
                continue
            value = parse_bytes(bytes_tok)
            if isinstance(value, str):
                drop(value)
                continue
            if value >= U32_LIMIT:
                drop("blob_bytes_ge_2^32")
                continue
            key = (region, day)
            vals = groups.get(key)
            if vals is None:
                vals = array("I")
                groups[key] = vals
                group_ms[key] = array("I")
                group_rw[key] = [0, 0]
            vals.append(value)
            group_ms[key].append(ts - day * DAY_MS)
            r, w = BOOLS[rd], BOOLS[wr]
            if r and not w:
                counters["rows_read_true_write_false"] += 1
                group_rw[key][0] += 1
            elif w and not r:
                counters["rows_read_false_write_true"] += 1
                group_rw[key][1] += 1
            elif r and w:
                counters["rows_read_and_write_both_true"] += 1
            else:
                counters["rows_read_and_write_both_false"] += 1
            if value > max_value:
                max_value = value
            counters["rows_kept"] += 1
            if counters["rows_read"] % 5_000_000 == 0:
                print(f"  rows_read={counters['rows_read']:,} groups={len(groups)}", flush=True)

    rows_read = counters["rows_read"]
    total_dropped = sum(dropped.values())
    print(f"rows_read={rows_read:,} kept={counters['rows_kept']:,} dropped={dropped} max_value={max_value:,}")
    if rows_read == 0:
        raise SystemExit("no rows")
    if dropped.get("blob_bytes_ge_2^32", 0) > args.max_over_u32:
        raise SystemExit(f"{dropped['blob_bytes_ge_2^32']} BlobBytes >= 2^32: move the recipe to uint64")
    if total_dropped > args.max_dropped_fraction * rows_read:
        raise SystemExit(f"too many dropped rows: {total_dropped} of {rows_read} ({dropped})")

    # Output.
    if samples_dir.exists():
        for old in samples_dir.iterdir():
            old.unlink()
    samples_dir.mkdir(parents=True, exist_ok=True)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)

    region_table: dict[str, dict] = {}
    skipped = []
    degenerate = []
    low_alphabet = []
    index_rows = []
    for key in sorted(groups):
        region, day = key
        vals = groups[key]
        ms = group_ms[key]
        n = len(vals)
        date = (dt.date(1970, 1, 1) + dt.timedelta(days=day)).strftime("%Y%m%d")
        entry = region_table.setdefault(region, {"rows": 0, "per_day": {}})
        entry["rows"] += n
        entry["per_day"][date] = n
        if n < args.min_accesses:
            skipped.append({"region": region, "utc_date": date, "accesses": n})
            continue
        counts_by_value = Counter(vals)
        mode_count = max(counts_by_value.values())
        mode_value = min(v for v, c in counts_by_value.items() if c == mode_count)
        if mode_count * 100 >= args.max_mode_share_percent * n:
            degenerate.append({"region": region, "utc_date": date, "accesses": n,
                               "mode_value": mode_value, "mode_count": mode_count,
                               "mode_share": round(mode_count / n, 6)})
            groups[key] = array("I")
            group_ms[key] = array("I")
            continue
        distinct = len(counts_by_value)
        if distinct < args.min_distinct_values:
            low_alphabet.append({"region": region, "utc_date": date, "accesses": n,
                                 "distinct_values": distinct,
                                 "mode_value": mode_value, "mode_count": mode_count,
                                 "mode_share": round(mode_count / n, 6)})
            groups[key] = array("I")
            group_ms[key] = array("I")
            continue
        # Stable sort by ms-within-day: equal timestamps keep file order.
        order = sorted(range(n), key=ms.__getitem__)
        ordered = array("I", (vals[i] for i in order))
        del order
        payload = ordered.tobytes()
        name = f"{region}_{date}.u32"
        (samples_dir / name).write_bytes(payload)
        index_rows.append({
            "dataset_id": args.dataset_id,
            "series_id": SERIES_ID,
            "sample_path": f"samples/{args.dataset_id}/{SERIES_ID}/{name}",
            "numeric_kind": "uint",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(payload),
            "value_count": n,
            "region": region,
            "utc_date": date,
            "read_accesses": group_rw[key][0],
            "write_accesses": group_rw[key][1],
            "min": min(ordered),
            "max": max(ordered),
            "distinct_values": distinct,
            "zero_values": ordered.count(0),
            "values_over_65535": sum(1 for v in ordered if v > 65535),
            "mode_value": mode_value,
            "mode_count": mode_count,
            "mode_share": round(mode_count / n, 6),
            "sha256": hashlib.sha256(payload).hexdigest(),
        })
        groups[key] = array("I")  # release memory
        group_ms[key] = array("I")

    if not index_rows:
        raise SystemExit("no region-day group reached the minimum size")
    with open(index_path, "w", encoding="utf-8") as handle:
        for row in index_rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")

    counts = sorted(r["value_count"] for r in index_rows)
    mid = len(counts) // 2
    median = counts[mid] if len(counts) % 2 else (counts[mid - 1] + counts[mid]) / 2
    total_bytes = sum(r["sample_size_bytes"] for r in index_rows)
    if total_bytes > 1_000_000_000:
        raise SystemExit(f"primary output too large: {total_bytes}")
    constant = sum(1 for r in index_rows if r["distinct_values"] == 1)
    if constant == len(index_rows):
        raise SystemExit("every sample is constant")
    stats = {
        "dataset_id": args.dataset_id,
        "source": Path(args.source).name,
        "counters": counters,
        "dropped": dropped,
        "max_blob_bytes_kept": max_value,
        "min_accesses_per_sample": args.min_accesses,
        "regions": len(region_table),
        "region_table": region_table,
        "skipped_small_groups": skipped,
        "skipped_small_group_rows": sum(s["accesses"] for s in skipped),
        "max_mode_share_percent": args.max_mode_share_percent,
        "skipped_degenerate_groups": degenerate,
        "skipped_degenerate_group_rows": sum(s["accesses"] for s in degenerate),
        "min_distinct_values": args.min_distinct_values,
        "skipped_low_alphabet_groups": low_alphabet,
        "skipped_low_alphabet_group_rows": sum(s["accesses"] for s in low_alphabet),
        "samples": len(index_rows),
        "constant_samples": constant,
        "emitted_values": sum(counts),
        "emitted_bytes": total_bytes,
        "median_sample_values": median,
    }
    stats_path.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"samples={len(index_rows)} values={sum(counts):,} bytes={total_bytes:,} median={median} "
          f"regions={len(region_table)} skipped_groups={len(skipped)} "
          f"skipped_rows={stats['skipped_small_group_rows']:,} degenerate_groups={len(degenerate)} "
          f"degenerate_rows={stats['skipped_degenerate_group_rows']:,} "
          f"low_alphabet_groups={len(low_alphabet)} "
          f"low_alphabet_rows={stats['skipped_low_alphabet_group_rows']:,} constant_samples={constant}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
