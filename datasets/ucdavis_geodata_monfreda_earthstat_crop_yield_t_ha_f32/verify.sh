#!/usr/bin/env bash
# Independently re-derive every sample from the local zip (stdlib zipfile,
# separate TIFF/PackBits reader, whole-raster array filter), byte-compare, and
# re-check the valid-cell rule (> 0 and finite), crop rule, index fields,
# stored-float32 min/max, degeneracy bounds and manifest totals.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ucdavis_geodata_monfreda_earthstat_crop_yield_t_ha_f32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
mkdir -p "$LOG_DIR"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1

python3 -I "$RECIPE_DIR/scripts/verify_samples.py" selftest
python3 -I "$RECIPE_DIR/scripts/verify_samples.py" "$RECIPE_DIR" "$DOWNLOAD_DIR" "$DATA_ROOT"
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
