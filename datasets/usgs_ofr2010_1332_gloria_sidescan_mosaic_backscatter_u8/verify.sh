#!/usr/bin/env bash
# Independently re-decode every pinned sheet and check samples, index,
# fill rule, manifest totals and non-degeneracy.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="usgs_ofr2010_1332_gloria_sidescan_mosaic_backscatter_u8"
DATA_DIR="${DATA_DIR:-.data}"
[[ "$DATA_DIR" = /* ]] || DATA_DIR="$REPO_ROOT/$DATA_DIR"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_dir=$DATA_DIR"

python3 -I -B "$RECIPE_DIR/scripts/verify_gloria.py" "$RECIPE_DIR" "$DATA_DIR"
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
