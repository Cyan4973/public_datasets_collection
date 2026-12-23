#!/usr/bin/env python3
"""Build int16 FSCV working-electrode current samples from pinned .hdcv files."""
from __future__ import annotations

import argparse
import array
import hashlib
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hdcv  # noqa: E402

DATASET_ID = "uva_dataverse_donarski_hdcv_fscv_carbon_fiber_current_i16"
SERIES_ID = "fscv_working_electrode_current_code_i16"
MAX_RESIDUAL = 0.01


def read_files_tsv(path: Path) -> list[dict]:
    lines = path.read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    rows = [dict(zip(header, line.split("\t"))) for line in lines[1:] if line.strip()]
    for r in rows:
        r["datafile_id"] = int(r["datafile_id"])
        r["filesize"] = int(r["filesize"])
        r["n_scans"] = int(r["n_scans"])
    ids = [r["datafile_id"] for r in rows]
    if ids != sorted(set(ids)):
        raise SystemExit("files.tsv must be sorted by unique datafile id")
    return rows


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--files-tsv", required=True)
    ap.add_argument("--downloads", required=True)
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()
    data_root = Path(args.data_root)
    downloads = Path(args.downloads)
    rows = read_files_tsv(Path(args.files_tsv))
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    out_dir.mkdir(parents=True, exist_ok=True)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.bin"):
        stale.unlink()

    index_rows = []
    per_file = []
    agg = hashlib.sha256()
    total_values = 0
    for r in rows:
        fid = r["datafile_id"]
        src = downloads / f"{fid}.hdcv"
        buf = src.read_bytes()
        if len(buf) != r["filesize"]:
            raise SystemExit(f"{fid}: size {len(buf)} != pinned {r['filesize']}")
        info = hdcv.locate(buf)
        problems = hdcv.config_problems(info["config"])
        if problems:
            raise SystemExit(f"{fid}: config mismatch {problems}")
        if info["n_scans"] != r["n_scans"]:
            raise SystemExit(f"{fid}: n_scans {info['n_scans']} != pinned {r['n_scans']}")
        vals = hdcv.read_current(buf, info)
        uniq = sorted(set(vals))
        if any(not math.isfinite(x) for x in uniq):
            raise SystemExit(f"{fid}: non-finite current value")
        # Gain sanity check: the per-file linear slope must be the gain-1000 step.
        step, _ = hdcv.fit_lattice(uniq)
        mapping, worst = hdcv.quantize_poly(uniq)
        if worst >= MAX_RESIDUAL:
            raise SystemExit(f"{fid}: lattice residual {worst:.4f} code >= {MAX_RESIDUAL}")
        codes = array.array("h", [mapping[v] for v in vals])
        if sys.byteorder != "little":
            codes.byteswap()
        raw = codes.tobytes()
        name = f"hdcv_{fid}.bin"
        (out_dir / name).write_bytes(raw)
        agg.update(raw)
        cmin, cmax = min(mapping.values()), max(mapping.values())
        if cmin == cmax:
            raise SystemExit(f"{fid}: constant series")
        n = len(codes)
        total_values += n
        index_rows.append(
            {
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
                "numeric_kind": "int",
                "bit_width": 16,
                "endianness": "little",
                "element_size_bytes": 2,
                "sample_size_bytes": len(raw),
                "value_count": n,
                "datafile_id": fid,
                "n_scans": info["n_scans"],
                "points_per_scan": hdcv.POINTS_PER_SCAN,
                "linear_step_na": step,
                "max_residual_code": worst,
                "distinct_codes": len(uniq),
                "min": cmin,
                "max": cmax,
                "directory": r["directory"],
                "label": r["label"],
            }
        )
        per_file.append({"datafile_id": fid, "step": step, "worst": worst, "min": cmin, "max": cmax})
        print(
            f"{fid}: scans={info['n_scans']} values={n} linear_step={step:.9f} "
            f"resid={worst:.5f} codes={cmin}..{cmax} distinct={len(uniq)}"
        )
    with index_path.open("w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    steps = [p["step"] for p in per_file]
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(index_rows),
        "total_values": total_values,
        "total_size_bytes": 2 * total_values,
        "aggregate_sha256": agg.hexdigest(),
        "linear_step_min": min(steps),
        "linear_step_max": max(steps),
        "calibration_polynomial": list(hdcv.CAL_POLY),
        "max_residual_code": max(p["worst"] for p in per_file),
        "code_min": min(p["min"] for p in per_file),
        "code_max": max(p["max"] for p in per_file),
    }
    stats_path.write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(stats, sort_keys=True))


if __name__ == "__main__":
    main()
