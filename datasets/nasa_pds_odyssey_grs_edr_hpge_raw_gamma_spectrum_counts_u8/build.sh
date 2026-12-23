#!/usr/bin/env bash
# Build: decode RAW_SPECTRUM from the downloaded row windows (local files
# only) and emit one uint8 sample (channels 0..16382) per kept row.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_pds_odyssey_grs_edr_hpge_raw_gamma_spectrum_counts_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"
python3 -I "$RECIPE_DIR/scripts/grs_edr.py" self-test < /dev/null
python3 -I "$RECIPE_DIR/scripts/grs_edr.py" build --data-root "$DATA_ROOT" --sources "$RECIPE_DIR/sources.tsv" < /dev/null
echo "[$(date -Is)] build done dataset=$DATASET_ID"
