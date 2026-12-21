#!/usr/bin/env bash
# Verify: local files only. Re-runs the decoder self-test, then for every
# sample: re-checks the source COG's pinned size + MD5, re-decodes IFD 0 with
# the primary decoder and requires byte equality, re-decodes EVERY 1024x1024
# tile (all edge/corner tiles included) with an independent decoder (hand IFD
# walk, streaming inflate, plain-loop predictor over the padded row, crop) and
# requires equality, and re-applies the same code/degeneracy policy as build:
# every value must be in the documented EDM table 0..13, the dominant code must
# cover < 80% of the tile, >= 4 distinct codes, no duplicate rasters; index
# fields and manifest totals must match (scripts/edm_cog.py verify).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="aws_copernicus_dem_glo30_editing_mask_codes_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/edm_cog.py" selftest
python3 -I "$RECIPE_DIR/scripts/edm_cog.py" verify --data-dir "$DATA_ROOT" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
