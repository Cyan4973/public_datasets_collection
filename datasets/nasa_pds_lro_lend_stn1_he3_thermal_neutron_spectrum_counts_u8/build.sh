#!/usr/bin/env bash
# Build: decode the local LEND science EDR day files into one raw uint8 sample
# per day (86,400 seconds x 16 STN1 channels, row-major, stored order) and
# write the sample index. Local files only.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_pds_lro_lend_stn1_he3_thermal_neutron_spectrum_counts_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/lend_edr.py" self-test
rm -rf "$DATA_ROOT/samples/$DATASET_ID" "$DATA_ROOT/index/$DATASET_ID"
python3 -I "$RECIPE_DIR/scripts/lend_edr.py" build \
  --sources "$RECIPE_DIR/sources.tsv" \
  --fmt "$DOWNLOAD_DIR/lend_edr_sci.fmt" \
  --download-dir "$DOWNLOAD_DIR" \
  --data-root "$DATA_ROOT" \
  --dataset-id "$DATASET_ID"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
