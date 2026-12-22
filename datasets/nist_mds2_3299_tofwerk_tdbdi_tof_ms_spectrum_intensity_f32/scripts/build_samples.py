#!/usr/bin/env python3
"""Build TofData spectrum samples from the 22 downloaded TofDaq members.

Usage: build_samples.py <data_root>

For each pinned member: inflate the raw-deflate payload in memory (size and
CRC-32 checked), validate the run (tofh5.open_run), select SPECTRA_PER_RUN
complete spectra with tofh5.select, and write each selected TofData chunk
(one acquisition buffer, 181,440 little-endian float32 values) unchanged.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import tofh5  # noqa: E402

DATASET_ID = "nist_mds2_3299_tofwerk_tdbdi_tof_ms_spectrum_intensity_f32"
SERIES_ID = "tofdata_buffer_spectrum_mv_f32"


def main() -> None:
    data_root = Path(sys.argv[1])
    dl = data_root / "downloads" / DATASET_ID / "members"
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = data_root / "index" / DATASET_ID
    filt_dir = data_root / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, filt_dir):
        if d.exists():
            shutil.rmtree(d)
        d.mkdir(parents=True)
    pins = tofh5.read_pins(HERE / "members.tsv")
    rows = []
    runs = []
    regime = None
    for pin in pins:
        t0 = time.time()
        stem = pin["stem"]
        buf = tofh5.inflate_member(dl / f"{stem}.h5.deflate", pin["uncompressed_size"], pin["crc32"])
        run = tofh5.open_run(buf)
        key = (run["lsb_mv"], run["fullscale_v"], run["preamp_gain"])
        if regime is None:
            regime = key
        elif key != regime:
            raise SystemExit(f"{stem}: ADC regime {key} differs from {regime}; not mixing")
        skipped = 0
        nz = []
        for (w, b), data, st, sk in tofh5.select(run):
            skipped += sk
            name = f"{stem}__w{w:05d}_b{b:02d}.bin"
            path = out_dir / name
            path.write_bytes(data)
            nz.append(st["nonzero_count"])
            rows.append({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": str(path.relative_to(data_root)),
                "numeric_kind": "float",
                "bit_width": 32,
                "float_format": "ieee754",
                "endianness": "little",
                "element_size_bytes": 4,
                "sample_size_bytes": len(data),
                "value_count": tofh5.NBINS,
                "run": stem,
                "zip_member": pin["zip_name"],
                "write": w,
                "buf": b,
                "lsb_mv": run["lsb_mv"],
                "ion_mode": run["ion_mode"],
                "nbr_waveforms": run["nbr_waveforms"],
                "mass_axis_first_mz": run["mass_first"],
                "mass_axis_last_mz": run["mass_last"],
                "nonzero_count": st["nonzero_count"],
                "zero_fraction": round(st["zero_fraction"], 6),
                "distinct_nonzero": st["distinct_nonzero"],
                "k_min": st["k_min"],
                "k_max": st["k_max"],
                "lattice_worst_ulp": st["lattice_worst_ulp"],
                "min": st["min"],
                "max": st["max"],
                "sha256": hashlib.sha256(data).hexdigest(),
            })
        nz.sort()
        summary = {
            "run": stem,
            "inflated_bytes": len(buf),
            "tofdata_dims": run["dims"],
            "nbr_writes": run["n_writes"],
            "chunks_present": run["chunks_present"],
            "chunks_allocatable": run["chunks_allocatable"],
            "complete_spectra": len(run["complete_keys"]),
            "selected": len(nz),
            "spectra_below_50_nonzero": run["scan"]["below_floor"],
            "spectra_all_zero": run["scan"]["all_zero"],
            "spectra_with_signal": len(run["scan"]["signal_keys"]),
            "skipped_below_20_distinct": skipped,
            "ion_mode": run["ion_mode"],
            "nbr_waveforms": run["nbr_waveforms"],
            "lsb_mv": run["lsb_mv"],
            "nonzero_min_median_max": [nz[0], nz[len(nz) // 2], nz[-1]],
            "mass_axis_mz": [run["mass_first"], run["mass_last"]],
        }
        runs.append(summary)
        print(f"run {stem}: writes={run['n_writes']} present={run['chunks_present']}/{run['chunks_allocatable']} "
              f"signal={len(run['scan']['signal_keys'])} below_floor={run['scan']['below_floor']} "
              f"all_zero={run['scan']['all_zero']} selected={len(nz)} skipped_distinct={skipped} nz(min/med/max)={summary['nonzero_min_median_max']} "
              f"ion_mode={run['ion_mode']} {time.time() - t0:.1f}s", flush=True)
        del buf, run
    with open(idx_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    total = sum(r["sample_size_bytes"] for r in rows)
    with open(filt_dir / "run_summary.json", "w", encoding="utf-8") as fh:
        json.dump({"runs": runs, "sample_count": len(rows), "total_size_bytes": total,
                   "value_count": sum(r["value_count"] for r in rows),
                   "nonzero_values": sum(r["nonzero_count"] for r in rows)}, fh, indent=1)
    print(f"samples={len(rows)} bytes={total} nonzero_values={sum(r['nonzero_count'] for r in rows)}")


if __name__ == "__main__":
    main()
