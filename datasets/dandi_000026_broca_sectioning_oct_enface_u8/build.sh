#!/usr/bin/env bash
# Build one raw uint8 [1271, 1230] sample per selected OCT z-plane from the
# locally cached plane blocks (no network).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dandi_000026_broca_sectioning_oct_enface_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

export PYTHONDONTWRITEBYTECODE=1
python3 -I "$RECIPE_DIR/scripts/selftest.py"
DL="$DATA_ROOT/downloads/$DATASET_ID"
[ -s "$DL/inventory.tsv" ] || { echo "ERROR: run download.sh first (missing $DL/inventory.tsv)" >&2; exit 1; }
python3 -I "$RECIPE_DIR/scripts/oct_tiff.py" check-metadata --download-dir "$DL"
python3 -I "$RECIPE_DIR/scripts/oct_tiff.py" check-container --download-dir "$DL"
python3 -I "$RECIPE_DIR/scripts/oct_tiff.py" build --data-root "$DATA_ROOT" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
