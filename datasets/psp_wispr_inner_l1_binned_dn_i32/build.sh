#!/usr/bin/env bash
# Build little-endian int32 WISPR-Inner L1 image samples from the local pinned FITS files only.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="psp_wispr_inner_l1_binned_dn_i32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

if [[ ! -s "$DATA_ROOT/downloads/$DATASET_ID/download_plan.tsv" ]]; then
  echo "FATAL missing download_plan.tsv; run download.sh first" >&2
  exit 1
fi
python3 -I "$RECIPE_DIR/scripts/selftest.py"
python3 -I "$RECIPE_DIR/scripts/build.py" --data-root "$DATA_ROOT" --sources "$RECIPE_DIR/sources.tsv"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
