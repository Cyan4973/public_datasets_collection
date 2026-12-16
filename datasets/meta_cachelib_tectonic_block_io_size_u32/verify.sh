#!/usr/bin/env bash
# Independently re-derive every 30-minute window sample from the local window
# files and check bytes, index, statistics, degeneracy, stray files and
# manifest totals.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="meta_cachelib_tectonic_block_io_size_u32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/verify_windows.py" \
  --dataset-id "$DATASET_ID" \
  --data-root "$DATA_ROOT" \
  --windows-tsv "$RECIPE_DIR/scripts/windows.tsv" \
  --manifest "$RECIPE_DIR/manifest.toml" \
  --max-drop-fraction 0.0001 \
  --max-mode-share 0.99 \
  --min-distinct 16

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
