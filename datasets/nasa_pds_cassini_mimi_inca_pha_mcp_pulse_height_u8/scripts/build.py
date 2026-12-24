#!/usr/bin/env python3
"""Build: one raw uint8 sample per day per series from the local PHA CSVs."""
import argparse
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import inca_pha  # noqa: E402

DATASET_ID = "nasa_pds_cassini_mimi_inca_pha_mcp_pulse_height_u8"
SERIES = {
    "front": ("inca_pha_front_start_mcp_pulse_height_u8", "Pulse_Height_Front"),
    "rear": ("inca_pha_rear_stop_mcp_pulse_height_u8", "Pulse_Height_Rear"),
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--days", required=True)
    args = ap.parse_args()
    root = args.data_root
    dl = os.path.join(root, "downloads", DATASET_ID)
    out_root = os.path.join(root, "samples", DATASET_ID)
    idx_dir = os.path.join(root, "index", DATASET_ID)
    filt_dir = os.path.join(root, "filtered", DATASET_ID)
    for d in (idx_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    for key, (sid, _) in SERIES.items():
        sdir = os.path.join(out_root, sid)
        os.makedirs(sdir, exist_ok=True)
        for name in os.listdir(sdir):
            if name.endswith(".bin"):
                os.remove(os.path.join(sdir, name))

    rows = []
    stats = []
    with open(args.days, encoding="utf-8") as fh:
        lines = [ln.rstrip("\n").split("\t") for ln in fh if ln.strip()]
    for day, fname, year, size, md5, records, _label_sha in lines[1:]:
        csv_path = os.path.join(dl, fname)
        lab_path = os.path.join(dl, fname[:-4] + ".xml")
        if not (os.path.isfile(csv_path) and os.path.isfile(lab_path)):
            raise SystemExit(f"FATAL: missing local product {fname} (run download.sh)")
        front, rear, st = inca_pha.parse_product(csv_path, lab_path, fname, int(size), md5, int(records))
        for key, arr in (("front", front), ("rear", rear)):
            sid, field = SERIES[key]
            if len(set(arr)) < 2:
                raise SystemExit(f"FATAL: {fname} {field} is constant")
            rel = f"samples/{DATASET_ID}/{sid}/IPHA0_{day}_{field.lower()}.bin"
            data = bytes(arr)
            with open(os.path.join(root, rel), "wb") as out:
                out.write(data)
            rows.append({
                "dataset_id": DATASET_ID,
                "series_id": sid,
                "sample_path": rel,
                "numeric_kind": "uint",
                "bit_width": 8,
                "endianness": "little",
                "element_size_bytes": 1,
                "sample_size_bytes": len(data),
                "value_count": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
                "min": min(arr),
                "max": max(arr),
                "distinct_values": len(set(arr)),
                "day": day,
                "source_file": fname,
                "source_field": field,
            })
        st.update({"day": day, "source_file": fname})
        stats.append(st)
        print(f"built day={day} events={st['sci_rows']} bitrate={st['sensor_bitrate_counts']} "
              f"coinc={st['coincidence_fraction']}", flush=True)

    with open(os.path.join(idx_dir, "samples.jsonl"), "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    with open(os.path.join(filt_dir, "ingest_stats.json"), "w", encoding="utf-8") as fh:
        json.dump(stats, fh, indent=1, sort_keys=True)
    for key, (sid, _) in SERIES.items():
        sel = [r for r in rows if r["series_id"] == sid]
        print(f"series={sid} samples={len(sel)} bytes={sum(r['sample_size_bytes'] for r in sel)}")


if __name__ == "__main__":
    main()
