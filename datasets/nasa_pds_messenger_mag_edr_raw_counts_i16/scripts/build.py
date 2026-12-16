#!/usr/bin/env python3
"""Build: emit one little-endian int16 sample per daily MAG EDR table per axis.

Series (primary):
  sample_z_i16 : SAMPLE_Z counts of every row of the day, row order
  sample_x_i16 : SAMPLE_X counts of every row of the day, row order
SAMPLE_Y and TIME_TAG are parsed and checked but not emitted.
"""
import argparse
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mag_tab import parse_table  # noqa: E402

DATASET_ID = "nasa_pds_messenger_mag_edr_raw_counts_i16"
SERIES = (("sample_z_i16", "SAMPLE_Z"), ("sample_x_i16", "SAMPLE_X"))


def read_days(path):
    days = []
    with open(path) as f:
        header = f.readline().rstrip("\n").split("\t")
        for line in f:
            if line.strip():
                days.append(dict(zip(header, line.rstrip("\n").split("\t"))))
    return days


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--days", required=True)
    a = ap.parse_args()
    root = a.data_root
    dl = os.path.join(root, "downloads", DATASET_ID, "tab")
    sample_root = os.path.join(root, "samples", DATASET_ID)
    index_dir = os.path.join(root, "index", DATASET_ID)
    filt_dir = os.path.join(root, "filtered", DATASET_ID)
    for sid, _ in SERIES:
        d = os.path.join(sample_root, sid)
        os.makedirs(d, exist_ok=True)
        for fn in os.listdir(d):
            if fn.endswith(".bin"):
                os.remove(os.path.join(d, fn))
    os.makedirs(index_dir, exist_ok=True)
    os.makedirs(filt_dir, exist_ok=True)
    if sys.byteorder != "little":
        sys.exit("FATAL: build expects a little-endian host")

    days = read_days(a.days)
    rows_out = []
    stats_out = {}
    totals = {sid: [0, 0] for sid, _ in SERIES}
    for day in days:
        pid = day["product_id"]
        tab = os.path.join(dl, pid + ".TAB")
        if not os.path.exists(tab):
            sys.exit(f"FATAL: missing local table {tab} (run download.sh)")
        stats, x, _y, z = parse_table(tab, int(day["rows"]))
        if stats["rows_kept"] != int(day["rows"]):
            sys.exit(f"FATAL: {pid} kept {stats['rows_kept']} of {day['rows']} rows")
        stats["date"] = day["date"]
        stats_out[pid] = stats
        for sid, field in SERIES:
            arr = z if field == "SAMPLE_Z" else x
            blob = arr.tobytes()
            rel = os.path.join("samples", DATASET_ID, sid, pid + ".bin")
            with open(os.path.join(root, rel), "wb") as f:
                f.write(blob)
            rows_out.append({
                "dataset_id": DATASET_ID,
                "series_id": sid,
                "sample_path": rel,
                "numeric_kind": "int",
                "bit_width": 16,
                "endianness": "little",
                "element_size_bytes": 2,
                "sample_size_bytes": len(blob),
                "value_count": len(arr),
                "source_product_id": pid,
                "source_field": field,
                "date_utc": day["date"],
                "min": min(arr),
                "max": max(arr),
                "sha256": hashlib.sha256(blob).hexdigest(),
            })
            totals[sid][0] += 1
            totals[sid][1] += len(blob)
        print(f"built {pid} {day['date']} rows={stats['rows']} "
              f"z=[{stats['z_min']},{stats['z_max']}] x=[{stats['x_min']},{stats['x_max']}] "
              f"steps_not_0p05={stats['steps_not_0p05']}", flush=True)

    with open(os.path.join(index_dir, "samples.jsonl"), "w") as f:
        for r in rows_out:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    with open(os.path.join(filt_dir, "ingest_stats.json"), "w") as f:
        json.dump({"days": stats_out, "totals": totals}, f, indent=1, sort_keys=True)
    for sid, (n, b) in totals.items():
        print(f"series {sid}: samples={n} bytes={b}")


if __name__ == "__main__":
    main()
