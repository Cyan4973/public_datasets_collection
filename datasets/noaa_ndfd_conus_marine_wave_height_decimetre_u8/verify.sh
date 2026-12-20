#!/usr/bin/env bash
# Independently re-derive every sample from the downloaded NDFD bulletins (separate
# framing/section walker and a value-by-value bit-reader decoder with its own
# missing-value handling) and check the index, manifest totals, scope, value domain
# and non-degeneracy.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="noaa_ndfd_conus_marine_wave_height_decimetre_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"
python3 -I "$RECIPE_DIR/scripts/verify_waveh.py" "$DATA_ROOT" "$RECIPE_DIR/manifest.toml" "$RECIPE_DIR/scripts/sources.tsv"
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
