#!/usr/bin/env python3
"""Emit the stored uint8 VolumeServer codes for each pinned entry and map.

Usage: build_samples.py ENTRIES_TSV DATA_ROOT
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import volserver_entry as ve  # noqa: E402

DATASET_ID = "rcsb_volserver_xray_2fofc_density_u8"
SERIES = {
    "fofc2": "xray_2fofc_density_codes_u8",
    "fofc": "xray_fofc_difference_density_codes_u8",
}


def main() -> int:
    entries_tsv, data_root = sys.argv[1], Path(sys.argv[2])
    pins = ve.load_entries(entries_tsv)
    dl = data_root / "downloads" / DATASET_ID
    ledger = {}
    for line in (dl / "codes_sha256.tsv").read_text().splitlines():
        pid, a, b = line.split("\t")
        ledger[pid] = (a, b)
    samples_root = data_root / "samples" / DATASET_ID
    index_dir = data_root / "index" / DATASET_ID
    filt_dir = data_root / "filtered" / DATASET_ID
    for d in [index_dir, filt_dir] + [samples_root / s for s in SERIES.values()]:
        d.mkdir(parents=True, exist_ok=True)
    rows = {k: [] for k in SERIES}
    meta_rows = []
    for pin in pins:
        pid = pin["pdb_id"]
        dec = ve.decode_response(dl / "cells" / f"{pid}.bcif")
        meta = ve.check_against_pin(dec, pin)
        if ledger.get(pid) != (meta["fofc2"]["codes_sha256"], meta["fofc"]["codes_sha256"]):
            raise SystemExit(f"{pid}: decoded codes differ from the download-time ledger")
        server = dec["server"]
        meta_rows.append({"pdb_id": pid, "server_version": server["server_version"],
                          "encoder": dec["encoder"], "bcif_version": dec["bcif_version"],
                          "server_datetime_utc": server["datetime_utc"], "maps": meta})
        for key, series in SERIES.items():
            codes = dec["maps"][key]["codes"]
            rel = f"samples/{DATASET_ID}/{series}/{pid}.bin"
            tmp = data_root / (rel + ".tmp")
            with open(tmp, "wb") as fh:
                fh.write(codes)
            os.replace(tmp, data_root / rel)
            m = meta[key]
            rows[key].append({
                "dataset_id": DATASET_ID, "series_id": series, "sample_path": rel,
                "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
                "element_size_bytes": 1, "sample_size_bytes": len(codes), "value_count": len(codes),
                "pdb_id": pid, "map": dec["maps"][key]["name"],
                "sample_shape_axis_order": m["sample_count"], "axis_order": m["axis_order"],
                "layout": "sample_count[0] fastest, sample_count[2] slowest",
                "sample_rate": 1, "spacegroup_number": m["spacegroup_number"],
                "cell_size_angstrom": m["cell_size"], "cell_angles_deg": m["cell_angles"],
                "quantization": "IntervalQuantization", "num_steps": m["num_steps"],
                "rho_min": m["rho_min"], "rho_max": m["rho_max"],
                "rho_mean": m["rho_mean"], "rho_sigma": m["rho_sigma"],
                "dequantize": "rho = rho_min + code * (rho_max - rho_min) / 254",
                "server_version": server["server_version"],
                "min": m["code_min"], "max": m["code_max"], "sha256": m["codes_sha256"],
            })
        print(f"built {pid} voxels={pin['voxels']}")
    with open(index_dir / "samples.jsonl.tmp", "w") as fh:
        for key in SERIES:
            for r in rows[key]:
                fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(index_dir / "samples.jsonl.tmp", index_dir / "samples.jsonl")
    with open(filt_dir / "entry_metadata.jsonl", "w") as fh:
        for r in meta_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    summary = {SERIES[key]: {"samples": len(rows[key]),
                    "bytes": sum(r["sample_size_bytes"] for r in rows[key])} for key in SERIES}
    (filt_dir / "build_summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary))
    return 0


if __name__ == "__main__":
    sys.exit(main())
