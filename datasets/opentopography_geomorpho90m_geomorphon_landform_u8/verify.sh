#!/usr/bin/env bash
# Verify: local files only. Self-tests an independent TIFF/Deflate reader
# (scripts/verify_geom.py, no code shared with the builder), re-derives every
# tile of the pinned archives (sizes and SHA-256 pins from manifest.toml),
# re-applies the fill rule and selection, and checks each emitted sample's
# SHA-256, histogram, min/max, fill (< 80% any value, >= 95% nonzero, no class
# > 60%), >= 8 landform classes present, index fields, and manifest totals.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="opentopography_geomorpho90m_geomorphon_landform_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/verify_geom.py" selftest
python3 -I "$RECIPE_DIR/scripts/verify_geom.py" verify --data-dir "$DATA_ROOT" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
