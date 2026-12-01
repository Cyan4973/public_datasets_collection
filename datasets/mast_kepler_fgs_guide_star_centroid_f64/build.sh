#!/usr/bin/env bash
# Build little-endian float64 interleaved [CENTCOL, CENTROW] samples, one per
# (quarter, FGS module, guide star), from the local quarterly FLC tarballs only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mast_kepler_fgs_guide_star_centroid_f64"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"
[[ -s "$DL/download_inventory.tsv" ]] || { echo "run download.sh first (no inventory)" >&2; exit 1; }
python3 -I "$RECIPE_DIR/scripts/fgs.py" build \
  --quarters 05 10 \
  --archives "$DL/kplr-flc-q05-xx.txt.tar.gz" "$DL/kplr-flc-q10-xx.txt.tar.gz" \
  --ancillary "$DL/kplr-anc-2017013163000.txt" \
  --samples-dir "$DATA_ROOT/samples/$DATASET_ID" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --data-root "$DATA_ROOT"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
