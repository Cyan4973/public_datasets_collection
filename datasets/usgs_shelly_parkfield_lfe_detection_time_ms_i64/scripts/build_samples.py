#!/usr/bin/env python3
"""Build one int64 LFE detection-time sample per LFE family.

Input: LFEcat_Apr2001-Apr2024.csv (Shelly 2024, USGS ScienceBase
67069991d34ef5df0d802308). Output: samples/<id>/<series>/<family>.bin, raw
little-endian int64 milliseconds since 1970-01-01 UTC, in published file order,
plus index/<id>/samples.jsonl and filtered/<id>/build_stats.json.

Time conversion uses integer arithmetic only (no float()):
  centis = int(s_of_day integer part) * 100 + fraction right-padded to 2 digits
  ms     = calendar.timegm((year, month, day, 0, 0, 0)) * 1000 + centis * 10
Rows must satisfy centis % 5 == 0 (0.05 s detection lattice) and
hr*360000 + min*6000 + sec_centis == centis; otherwise the build is fatal.
"""
import argparse
import calendar
import hashlib
import json
import os
import re
import sys
from array import array

DATASET_ID = "usgs_shelly_parkfield_lfe_detection_time_ms_i64"
SERIES_ID = "lfe_detection_time_ms_i64"
CSV_NAME = "LFEcat_Apr2001-Apr2024.csv"
HEADER = "year,month,day,s_of_day,hr,min,sec,ccsum,meancc,med_cc,seqday,ID,latitude,longitude,depth,n_chan"
MIN_FAMILY_VALUES = 1000
FIRST_DATE = (2001, 4, 1)
LAST_DATE = (2024, 4, 30)
FAMILY_RE = re.compile(r"^[A-Za-z0-9_]+$")


def centis_of(text, what, row):
    """Parse a non-negative decimal string into integer hundredths, no floats."""
    ip, dot, fp = text.partition(".")
    if not ip.isdigit() or (dot and fp and not fp.isdigit()):
        sys.exit(f"FATAL row {row}: bad {what} {text!r}")
    if len(fp) > 2 and set(fp[2:]) != {"0"}:
        sys.exit(f"FATAL row {row}: {what} has more than 2 significant decimals {text!r}")
    return int(ip) * 100 + int((fp + "00")[:2])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--download-dir", required=True)
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()

    data_root = args.data_root
    csv_path = os.path.join(args.download_dir, CSV_NAME)
    sample_dir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    index_dir = os.path.join(data_root, "index", DATASET_ID)
    filtered_dir = os.path.join(data_root, "filtered", DATASET_ID)
    for d in (index_dir, filtered_dir):
        os.makedirs(d, exist_ok=True)
    if os.path.isdir(sample_dir):
        for n in os.listdir(sample_dir):
            if n.endswith(".bin"):
                os.remove(os.path.join(sample_dir, n))
    os.makedirs(sample_dir, exist_ok=True)

    lo_ms = calendar.timegm(FIRST_DATE + (0, 0, 0)) * 1000
    hi_ms = (calendar.timegm(LAST_DATE + (0, 0, 0)) + 86400) * 1000

    fam_values = {}   # family -> list of ms, file order
    fam_order = []    # first-appearance order
    fam_loc = {}      # family -> set of (lat, lon, depth) strings
    day_cache = {}
    rows = 0
    global_inversions = 0
    s_of_day_ge_86400 = 0
    prev_ms = None
    with open(csv_path, "r", encoding="ascii", newline="") as f:
        header = f.readline().rstrip("\r\n")
        if header != HEADER:
            sys.exit(f"FATAL: header changed: {header!r}")
        for line_no, line in enumerate(f, start=2):
            p = line.rstrip("\r\n").split(",")
            if len(p) != 16:
                sys.exit(f"FATAL row {line_no}: {len(p)} fields")
            try:
                y, m, d, hr, mi = int(p[0]), int(p[1]), int(p[2]), int(p[4]), int(p[5])
            except ValueError:
                sys.exit(f"FATAL row {line_no}: non-integer date/hour/minute {p[:7]}")
            if not (1 <= m <= 12 and 1 <= d <= calendar.monthrange(y, m)[1]):
                sys.exit(f"FATAL row {line_no}: invalid date {y}-{m}-{d}")
            cs = centis_of(p[3], "s_of_day", line_no)
            sec_cs = centis_of(p[6], "sec", line_no)
            if cs % 5 != 0:
                sys.exit(f"FATAL row {line_no}: s_of_day {p[3]!r} off the 0.05 s lattice")
            if hr * 360000 + mi * 6000 + sec_cs != cs or not (0 <= mi <= 59) or sec_cs >= 6100:
                sys.exit(f"FATAL row {line_no}: hr/min/sec {p[4]}/{p[5]}/{p[6]} disagree with s_of_day {p[3]}")
            if cs >= 8640000:
                s_of_day_ge_86400 += 1
            key = (y, m, d)
            base = day_cache.get(key)
            if base is None:
                base = calendar.timegm((y, m, d, 0, 0, 0)) * 1000
                day_cache[key] = base
            ms = base + cs * 10
            if not (lo_ms <= ms < hi_ms):
                sys.exit(f"FATAL row {line_no}: time {ms} outside 2001-04-01..2024-04-30")
            if ms % 50 != 0:
                sys.exit(f"FATAL row {line_no}: ms {ms} not a multiple of 50")
            fam = p[11]
            if not FAMILY_RE.match(fam):
                sys.exit(f"FATAL row {line_no}: unexpected family ID {fam!r}")
            lst = fam_values.get(fam)
            if lst is None:
                lst = fam_values[fam] = []
                fam_order.append(fam)
                fam_loc[fam] = set()
            lst.append(ms)
            fam_loc[fam].add((p[12], p[13], p[14]))
            if prev_ms is not None and ms < prev_ms:
                global_inversions += 1
            prev_ms = ms
            rows += 1

    kept, skipped = [], []
    index_rows = []
    total_bytes = 0
    for fam in sorted(fam_values):
        vals = fam_values[fam]
        if len(vals) < MIN_FAMILY_VALUES:
            skipped.append({"family_id": fam, "value_count": len(vals)})
            continue
        inv = sum(1 for a, b in zip(vals, vals[1:]) if b < a)
        dup = sum(1 for a, b in zip(vals, vals[1:]) if b == a)
        arr = array("q", vals)
        if sys.byteorder != "little":
            arr.byteswap()
        blob = arr.tobytes()
        rel = os.path.join("samples", DATASET_ID, SERIES_ID, f"{fam}.bin")
        with open(os.path.join(data_root, rel), "wb") as out:
            out.write(blob)
        locs = sorted(fam_loc[fam])
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "int",
            "bit_width": 64,
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(blob),
            "value_count": len(vals),
            "family_id": fam,
            "family_location": [{"latitude": a, "longitude": b, "depth_km": c} for a, b, c in locs],
            "min": min(vals),
            "max": max(vals),
            "distinct_values": len(set(vals)),
            "order_inversions": inv,
            "equal_neighbors": dup,
            "sha256": hashlib.sha256(blob).hexdigest(),
        }
        index_rows.append(row)
        kept.append(fam)
        total_bytes += len(blob)

    with open(os.path.join(index_dir, "samples.jsonl"), "w") as f:
        for r in index_rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    counts = sorted(r["value_count"] for r in index_rows)
    stats = {
        "dataset_id": DATASET_ID,
        "csv_rows": rows,
        "families_total": len(fam_values),
        "families_kept": len(kept),
        "families_skipped_below_floor": skipped,
        "min_family_values": MIN_FAMILY_VALUES,
        "kept_values": sum(counts),
        "total_size_bytes": total_bytes,
        "per_family_counts": {r["family_id"]: r["value_count"] for r in index_rows},
        "value_count_min": counts[0] if counts else 0,
        "value_count_median": counts[len(counts) // 2] if counts else 0,
        "value_count_max": counts[-1] if counts else 0,
        "global_file_order_inversions": global_inversions,
        "within_family_order_inversions": sum(r["order_inversions"] for r in index_rows),
        "within_family_equal_neighbors": sum(r["equal_neighbors"] for r in index_rows),
        "families_with_multiple_locations": [r["family_id"] for r in index_rows if len(r["family_location"]) != 1],
        "rows_with_s_of_day_ge_86400": s_of_day_ge_86400,
    }
    with open(os.path.join(filtered_dir, "build_stats.json"), "w") as f:
        json.dump(stats, f, indent=1, sort_keys=True)
    summary = {k: v for k, v in stats.items() if k != "per_family_counts"}
    print(json.dumps(summary, sort_keys=True))
    if len(kept) < 5:
        sys.exit("FATAL: fewer than 5 families kept")


if __name__ == "__main__":
    main()
