#!/usr/bin/env bash
# Decode the chr17 row block of pixels/bin2_id (25 kb resolution) of the 24
# pinned 4DN RPE-1 mcools from the locally fetched HDF5 blocks and write one
# little-endian uint32 sample per file plus the sample index. Local files only.
set -euo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="fourdn_rpe1_dixon_mcool_25kb_pixel_bin2_id_u32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"
export PYTHONDONTWRITEBYTECODE=1
[ -f "$DATA_ROOT/downloads/$DATASET_ID/inventory.tsv" ] || { echo "ERROR: run download.sh first" >&2; exit 1; }
python3 "$RECIPE_DIR/scripts/selftest.py"
python3 "$RECIPE_DIR/scripts/fourdn_mcool.py" build --data-root "$DATA_ROOT" --recipe-dir "$RECIPE_DIR"
echo "[$(date -Is)] build done"
