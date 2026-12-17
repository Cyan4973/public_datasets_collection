#!/usr/bin/env bash
# Build int16 hundredths-of-percent TDT VWC samples (one probe x site x
# calendar year per sample) from the local COSMOS-UK API downloads.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ukceh_cosmos_uk_tdt_soil_vwc_30min_i16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

[[ -s "$DATA_ROOT/downloads/$DATASET_ID/download_plan.tsv" ]] || { echo "missing download_plan.tsv; run download.sh first" >&2; exit 1; }
python3 -I "$RECIPE_DIR/scripts/cosmos_tdt.py" build "$DATA_ROOT" "$RECIPE_DIR"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
