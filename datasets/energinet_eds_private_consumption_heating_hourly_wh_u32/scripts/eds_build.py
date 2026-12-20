#!/usr/bin/env python3
"""Build uint32 Wh samples (one per UTC calendar month) from the local CSVs."""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from eds_month import MonthError, parse_month  # noqa: E402

DATASET_ID = "energinet_eds_private_consumption_heating_hourly_wh_u32"
SERIES_ID = "eds_private_household_consumption_wh_u32"


def read_months(path):
    months = []
    with open(path, encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if not line.strip():
                continue
            row = dict(zip(header, line.rstrip("\n").split("\t")))
            months.append(row)
    return months


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--months", required=True)
    args = ap.parse_args()
    root = args.data_root
    dl = os.path.join(root, "downloads", DATASET_ID)
    out_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(root, "index", DATASET_ID)
    filt_dir = os.path.join(root, "filtered", DATASET_ID)
    for d in (out_dir, idx_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    for name in os.listdir(out_dir):
        if name.endswith(".bin") or name.endswith(".tmp"):
            os.remove(os.path.join(out_dir, name))

    if sys.byteorder != "little":
        raise SystemExit("this builder assumes a little-endian host for array('I').tofile")

    rows = []
    total_bytes = 0
    total_values = 0
    for m in read_months(args.months):
        month_id = m["month"]
        year, month = int(month_id[:4]), int(month_id[5:7])
        src = os.path.join(dl, f"{month_id}.csv")
        if not os.path.isfile(src):
            raise SystemExit(f"missing download {src}; run download.sh")
        try:
            values, st = parse_month(src, year, month)
        except MonthError as exc:
            raise SystemExit(f"invalid source {src}: {exc}")
        if values.itemsize != 4:
            raise SystemExit("array('I') is not 4 bytes on this platform")
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{month_id}.bin"
        dst = os.path.join(root, rel)
        with open(dst + ".tmp", "wb") as fh:
            values.tofile(fh)
        os.replace(dst + ".tmp", dst)
        size = len(values) * 4
        if os.path.getsize(dst) != size:
            raise SystemExit(f"size mismatch writing {dst}")
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": size,
            "value_count": len(values),
            "month_utc": month_id,
            "hours": st["hours"],
            "min_cells_per_hour": st["min_cells_per_hour"],
            "reduced_cell_hours": st["reduced_hours"],
            "median_cells_per_hour": st["median_cells_per_hour"],
            "max_cells_per_hour": st["max_cells_per_hour"],
            "min": st["min_wh"],
            "max": st["max_wh"],
            "unit": "Wh",
            "source_file": f"downloads/{DATASET_ID}/{month_id}.csv",
            "source_bytes": st["bytes"],
            "source_sha256": st["sha256"],
        }
        rows.append(row)
        total_bytes += size
        total_values += len(values)
        print(f"{month_id}: values={len(values)} bytes={size} wh={st['min_wh']}..{st['max_wh']} "
              f"cells/h={st['min_cells_per_hour']}/{st['median_cells_per_hour']}/{st['max_cells_per_hour']}")

    rows.sort(key=lambda r: r["sample_path"])
    idx = os.path.join(idx_dir, "samples.jsonl")
    with open(idx + ".tmp", "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(idx + ".tmp", idx)
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(rows),
        "total_size_bytes": total_bytes,
        "total_values": total_values,
    }
    with open(os.path.join(filt_dir, "build_summary.json"), "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=1, sort_keys=True)
        fh.write("\n")
    print(json.dumps(summary, sort_keys=True))


if __name__ == "__main__":
    main()
