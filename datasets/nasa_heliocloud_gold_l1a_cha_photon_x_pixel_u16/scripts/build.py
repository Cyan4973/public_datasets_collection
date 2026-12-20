#!/usr/bin/env python3
"""Build GOLD L1A Channel-A per-photon X pixel samples (uint16 LE) from local files only.

One sample per pinned one-minute L1A file that passes the dayside disk-scan
regime test (every packet Obs_Type == 1 and Slit_Position == 6, Channel_ID 0):
all Event_X values of that minute in file (photon arrival) order, unchanged.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import shutil
import struct
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gold_l1a  # noqa: E402

DATASET_ID = "nasa_heliocloud_gold_l1a_cha_photon_x_pixel_u16"
SERIES_ID = "gold_cha_event_x_pixel_u16"
FILL = 65535
X_MAX = 4095
MIN_PHOTONS = 1000


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    data = Path(args.data_dir)
    recipe = Path(args.recipe_dir)
    nc_dir = data / "downloads" / DATASET_ID / "nc"
    out_dir = data / "samples" / DATASET_ID / SERIES_ID
    idx_dir = data / "index" / DATASET_ID
    filt_dir = data / "filtered" / DATASET_ID
    rows = list(csv.DictReader(open(recipe / "sources.tsv", newline=""), delimiter="\t"))

    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    idx_dir.mkdir(parents=True, exist_ok=True)
    filt_dir.mkdir(parents=True, exist_ok=True)

    index_rows = []
    excluded = []
    for row in rows:
        path = nc_dir / row["filename"]
        if not path.is_file():
            raise SystemExit(f"missing local download {path}; run download.sh")
        raw = path.read_bytes()
        if len(raw) != int(row["size_bytes"]) or hashlib.md5(raw).hexdigest() != row["md5_etag"]:
            raise SystemExit(f"{row['filename']}: size/MD5 differs from the pin")
        gf = gold_l1a.GoldFile(raw)
        if gf.attrs().get("Logical_File_ID") != row["filename"][:-3]:
            raise SystemExit(f"{row['filename']}: Logical_File_ID mismatch")
        ok, why = gold_l1a.mode_check(gf)
        if not ok:
            excluded.append({"filename": row["filename"], "reason": why})
            print(f"excluded file={row['filename']} reason={why}")
            continue
        xbytes, code, elem, shape = gf.raw_bytes("Event_X")
        if (code, elem) != ("H", 2):
            raise SystemExit(f"{row['filename']}: Event_X is not uint16")
        n = len(xbytes) // 2
        if n != shape[0]:
            raise SystemExit(f"{row['filename']}: decoded {n} photons, dataspace says {shape[0]}")
        packets = sum(gf.values("Total_Packet_Events"))
        if packets != n:
            raise SystemExit(f"{row['filename']}: sum(Total_Packet_Events)={packets} != {n} photons")
        if n < MIN_PHOTONS:
            raise SystemExit(f"{row['filename']}: only {n} photons in a disk-scan minute")
        x = struct.unpack(f"<{n}H", xbytes)
        if FILL in x:
            raise SystemExit(f"{row['filename']}: Event_X holds the _FillValue 65535 (policy: fatal)")
        lo, hi = min(x), max(x)
        if hi > X_MAX:
            raise SystemExit(f"{row['filename']}: Event_X {hi} outside Valid_Range 0..4095")
        stem = row["filename"][:-3]
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{stem}.u16le.bin"
        (data / rel).write_bytes(xbytes)
        obs_id = sorted(set(gf.values("Obs_Id")))
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(xbytes),
            "value_count": n,
            "source_file": row["filename"],
            "source_key": row["key"],
            "day": row["day"],
            "obs_id": obs_id,
            "min": lo,
            "max": hi,
            "x0_count": x.count(0),
            "x1_count": x.count(1),
            "distinct_values": len(set(x)),
            "sha256": hashlib.sha256(xbytes).hexdigest(),
        })
        print(f"sample file={row['filename']} photons={n} distinct={len(set(x))} x0={x.count(0)} obs_id={obs_id}")

    with open(idx_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    report = {
        "pinned_files": len(rows),
        "samples": len(index_rows),
        "excluded": excluded,
        "total_values": sum(r["value_count"] for r in index_rows),
        "total_bytes": sum(r["sample_size_bytes"] for r in index_rows),
    }
    (filt_dir / "build_report.json").write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    print(f"build_summary samples={report['samples']} excluded={len(excluded)} "
          f"values={report['total_values']} bytes={report['total_bytes']}")
    if not index_rows:
        raise SystemExit("no samples built")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
