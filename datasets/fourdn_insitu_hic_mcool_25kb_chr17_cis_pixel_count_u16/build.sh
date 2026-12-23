#!/usr/bin/env bash
# Decode the chr17 x chr17 (cis) block of pixels/count (25 kb resolution) of
# the pinned 4DN in situ Hi-C mcools from the locally fetched HDF5 blocks and
# write one little-endian uint16 sample per kept file plus the sample index.
# Local files only.
set -euo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="fourdn_insitu_hic_mcool_25kb_chr17_cis_pixel_count_u16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"
export PYTHONDONTWRITEBYTECODE=1
[ -f "$DATA_ROOT/downloads/$DATASET_ID/inventory.tsv" ] || { echo "ERROR: run download.sh first" >&2; exit 1; }
python3 "$RECIPE_DIR/scripts/selftest.py"
python3 "$RECIPE_DIR/scripts/fourdn_mcool_count.py" build --data-root "$DATA_ROOT" --recipe-dir "$RECIPE_DIR"
echo "[$(date -Is)] build done"
