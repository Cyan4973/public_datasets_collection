#!/usr/bin/env bash
# Decode the downloaded per-gene BGZF ranges of the GPN-MSA hg38 score table and
# emit, per gene locus, the GPN-MSA scores of every scored SNV inside the gene
# span (file order: position-major, then alt in A/C/G/T order) as exact integer
# centi-units in little-endian int16. Local files only.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_songlab_gpn_msa_hg38_snv_score_centi_i16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

export RECIPE_DIR DATA_ROOT DATASET_ID
python3 -I - <<'PY'
from __future__ import annotations

import array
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
import gpn  # noqa: E402

DATASET_ID = os.environ["DATASET_ID"]
SERIES_ID = "gpn_msa_snv_score_centi_i16"
MAX_PRIMARY_BYTES = 1_000_000_000
data_root = Path(os.environ["DATA_ROOT"])
dl = data_root / "downloads" / DATASET_ID
out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
index_dir = data_root / "index" / DATASET_ID
filt_dir = data_root / "filtered" / DATASET_ID

lines = (recipe_dir / "genes.tsv").read_text(encoding="ascii").splitlines()
head = lines[0].split("\t")
genes = [dict(zip(head, ln.split("\t"))) for ln in lines[1:] if ln.strip()]

# loci must be non-overlapping
prev = None
for g in genes:
    key = (gpn.EXPECTED_NAMES.index(g["chrom"]), int(g["start"]), int(g["end"]))
    if prev and (key[0] < prev[0] or (key[0] == prev[0] and key[1] <= prev[2])):
        raise SystemExit(f"genes.tsv loci overlap or are unsorted at {g['gene']}")
    prev = key

# The tabix index must reproduce every pinned byte range.
tbi = gpn.parse_tbi(str(dl / "scores.tsv.bgz.tbi"))
for g in genes:
    lo, hi, _ = gpn.query_voffsets(tbi, g["chrom"], int(g["start"]), int(g["end"]))
    if (str(lo), str(hi)) != (g["lo_voffset"], g["hi_voffset"]):
        raise SystemExit(f"{g['gene']}: tabix offsets differ from genes.tsv")

for d in (out_dir, index_dir, filt_dir):
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True)


def job(g: dict) -> dict:
    stem = f"{g['chrom']}_{g['start']}_{g['end']}_{g['gene']}"
    rng = dl / "ranges" / f"{stem}.bgzf"
    buf = rng.read_bytes()
    if len(buf) != int(g["range_end"]) - int(g["range_start"]):
        raise SystemExit(f"{rng.name}: wrong size")
    r = gpn.extract_gene(buf, int(g["lo_voffset"]), g["chrom"], int(g["start"]), int(g["end"]))
    vals = r["values"]
    if len(vals) < 1000:
        raise SystemExit(f"{stem}: only {len(vals)} values")
    if r["bad_groups"]:
        raise SystemExit(f"{stem}: {r['bad_groups']} positions without exactly 3 alt rows")
    arr = array.array("h", vals)
    if sys.byteorder != "little":
        arr.byteswap()
    data = arr.tobytes()
    out = out_dir / f"{stem}.i16"
    out.write_bytes(data)
    span = int(g["end"]) - int(g["start"]) + 1
    return {"stem": stem, "gene": g["gene"], "chrom": g["chrom"], "start": int(g["start"]),
            "end": int(g["end"]), "values": len(vals), "positions": r["positions"],
            "scored_fraction": round(r["positions"] / span, 6),
            "first_pos": r["first_pos"], "last_pos": r["last_pos"],
            "min": min(vals), "max": max(vals), "distinct": len(set(vals)),
            "abs_gt127": sum(1 for v in vals if v > 127 or v < -128),
            "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def safe_job(g: dict) -> dict:
    # SystemExit inside a Pool worker would kill it and hang pool.map.
    try:
        return job(g)
    except (SystemExit, gpn.RecipeError) as e:
        raise RuntimeError(f"{g['gene']}: {e}") from None


with multiprocessing.get_context("fork").Pool(min(8, os.cpu_count() or 1)) as pool:
    stats = pool.map(safe_job, genes, chunksize=1)

rows = []
total = 0
for st in stats:
    path = out_dir / f"{st['stem']}.i16"
    total += st["bytes"]
    if total > MAX_PRIMARY_BYTES:
        raise SystemExit("primary output would exceed 1,000,000,000 bytes")
    rows.append({
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "role": "primary",
        "sample_path": path.relative_to(data_root).as_posix(),
        "numeric_kind": "int",
        "bit_width": 16,
        "endianness": "little",
        "element_size_bytes": 2,
        "sample_size_bytes": st["bytes"],
        "value_count": st["values"],
        "natural_record_kind": "gene_locus",
        "sample_geometry": "per_snv_score_vector_in_file_order",
        "sample_rank": 1,
        "sample_axes": ["snv"],
        "gene": st["gene"],
        "chrom": st["chrom"],
        "gene_start": st["start"],
        "gene_end": st["end"],
        "scored_positions": st["positions"],
        "scored_fraction": st["scored_fraction"],
        "first_pos": st["first_pos"],
        "last_pos": st["last_pos"],
        "min": st["min"],
        "max": st["max"],
        "distinct_values": st["distinct"],
        "sha256": st["sha256"],
    })
    print(f"{st['stem']}: values={st['values']} positions={st['positions']} "
          f"scored={st['scored_fraction']} min={st['min']} max={st['max']} distinct={st['distinct']}")

with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
    for r in rows:
        fh.write(json.dumps(r, sort_keys=True) + "\n")

n_vals = sum(r["value_count"] for r in rows)
agg = hashlib.sha256()
for r in rows:
    agg.update(bytes.fromhex(r["sha256"]))
summary = {
    "dataset_id": DATASET_ID,
    "series_id": SERIES_ID,
    "sample_count": len(rows),
    "total_size_bytes": total,
    "value_count": n_vals,
    "median_sample_values": statistics.median(r["value_count"] for r in rows),
    "min_sample_values": min(r["value_count"] for r in rows),
    "max_sample_values": max(r["value_count"] for r in rows),
    "min": min(r["min"] for r in rows),
    "max": max(r["max"] for r in rows),
    "abs_gt127_fraction": round(sum(s["abs_gt127"] for s in stats) / n_vals, 6),
    "min_scored_fraction": min(r["scored_fraction"] for r in rows),
    "chromosomes": sorted({r["chrom"] for r in rows}, key=gpn.EXPECTED_NAMES.index),
    "aggregate_sha256_of_sample_sha256s": agg.hexdigest(),
}
(filt_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
print(json.dumps(summary, indent=1))
PY
echo "[$(date -Is)] build done dataset=$DATASET_ID"
