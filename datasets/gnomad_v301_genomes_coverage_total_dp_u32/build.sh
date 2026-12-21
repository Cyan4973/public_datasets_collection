#!/usr/bin/env bash
# Decode the downloaded window ranges (chr1..chr22, chrX; GRCh38 positions
# 31,000,001..32,250,000) and emit one uint32 little-endian total_DP vector per
# chromosome, rows in file (coordinate) order. Uses only local files.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="gnomad_v301_genomes_coverage_total_dp_u32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

export RECIPE_DIR DATA_ROOT DATASET_ID
python3 -I - <<'PY'
from __future__ import annotations

import hashlib
import json
import multiprocessing
import os
import shutil
import statistics
import sys
from pathlib import Path

recipe_dir = Path(os.environ["RECIPE_DIR"])
sys.path.insert(0, str(recipe_dir / "scripts"))
import gnomad_cov as G  # noqa: E402

DATASET_ID = os.environ["DATASET_ID"]
SERIES_ID = DATASET_ID
MAX_PRIMARY_BYTES = 1_000_000_000
CHROMS = [f"chr{i}" for i in range(1, 23)] + ["chrX"]
data_root = Path(os.environ["DATA_ROOT"])
dl = data_root / "downloads" / DATASET_ID
out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
index_dir = data_root / "index" / DATASET_ID
filt_dir = data_root / "filtered" / DATASET_ID

lines = (recipe_dir / "windows.tsv").read_text(encoding="ascii").splitlines()
head = lines[0].split("\t")
wins = [dict(zip(head, ln.split("\t"))) for ln in lines[1:] if ln.strip()]
if [w["chrom"] for w in wins] != CHROMS:
    raise SystemExit("windows.tsv must list chr1..chr22, chrX in order")

G.check_header(str(dl / "header_block_0_27219.bgzf"))

for d in (out_dir, index_dir, filt_dir):
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True)


def job(w: dict) -> dict:
    rng = dl / "ranges" / f"{w['chrom']}_{w['range_start']}_{w['range_end']}.bgzf"
    if rng.stat().st_size != int(w["range_end"]) - int(w["range_start"]):
        raise SystemExit(f"{rng.name}: wrong size")
    out = out_dir / f"{w['chrom']}.u32"
    st = G.parse_range(str(rng), w["chrom"], w["first_locus"], w["last_locus"], str(out))
    if w["rows"] != "-" and st["rows"] != int(w["rows"]):
        raise SystemExit(f"{w['chrom']}: {st['rows']} rows != pinned {w['rows']}")
    st["sha256"] = hashlib.sha256(out.read_bytes()).hexdigest()
    st["range"] = rng.name
    return st


def safe_job(w: dict) -> dict:
    # SystemExit inside a Pool worker would kill it and hang pool.map.
    try:
        return job(w)
    except SystemExit as e:
        raise RuntimeError(str(e)) from None


with multiprocessing.get_context("fork").Pool(min(8, os.cpu_count() or 1)) as pool:
    stats = pool.map(safe_job, wins)

rows = []
total = 0
for st in stats:
    path = out_dir / f"{st['chrom']}.u32"
    size = path.stat().st_size
    if size != 4 * st["rows"]:
        raise SystemExit(f"{path.name}: size {size} != 4 * {st['rows']}")
    total += size
    if total > MAX_PRIMARY_BYTES:
        raise SystemExit("primary output would exceed 1,000,000,000 bytes")
    if st["gap_count"]:
        print(f"NOTE {st['chrom']}: {st['gap_count']} position gaps inside the window, "
              f"{st['missing_positions']} positions absent; first gaps {st['gaps'][:5]}")
    rows.append({
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "role": "primary",
        "sample_path": path.relative_to(data_root).as_posix(),
        "numeric_kind": "uint",
        "bit_width": 32,
        "endianness": "little",
        "element_size_bytes": 4,
        "sample_size_bytes": size,
        "value_count": st["rows"],
        "natural_record_kind": "chromosome_window_coverage_track",
        "sample_geometry": "per_base_vector_in_coordinate_order",
        "sample_rank": 1,
        "sample_axes": ["reference_position"],
        "chrom": st["chrom"],
        "first_pos": st["first_pos"],
        "last_pos": st["last_pos"],
        "gap_count": st["gap_count"],
        "missing_positions": st["missing_positions"],
        "min": st["min"],
        "max": st["max"],
        "zero_fraction": round(st["zeros"] / st["rows"], 6),
        "above_65535_fraction": round(st["above_65535"] / st["rows"], 6),
        "distinct_values": st["distinct_values"],
        "sha256": st["sha256"],
    })
    print(f"{st['chrom']}: rows={st['rows']} pos={st['first_pos']}-{st['last_pos']} gaps={st['gap_count']} "
          f"min={st['min']} max={st['max']} zeros={st['zeros']} gt65535={st['above_65535']} "
          f"distinct={st['distinct_values']}")

with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
    for r in rows:
        fh.write(json.dumps(r, sort_keys=True) + "\n")

n_vals = sum(r["value_count"] for r in rows)
agg = hashlib.sha256()
for r in rows:
    agg.update(bytes.fromhex(r["sha256"]))
summary = {
    "dataset_id": DATASET_ID,
    "sample_count": len(rows),
    "total_size_bytes": total,
    "value_count": n_vals,
    "median_sample_values": statistics.median(r["value_count"] for r in rows),
    "zero_fraction_overall": round(sum(s["zeros"] for s in stats) / n_vals, 6),
    "above_65535_fraction_overall": round(sum(s["above_65535"] for s in stats) / n_vals, 6),
    "aggregate_sha256_of_sample_sha256s": agg.hexdigest(),
    "windows": stats,
}
(filt_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
print(json.dumps({k: v for k, v in summary.items() if k != "windows"}, indent=1))
PY
echo "[$(date -Is)] build done dataset=$DATASET_ID"
