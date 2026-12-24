#!/usr/bin/env bash
# Decode the primary SBE 3plus temperature sensor's 24-bit frequency word
# (N = 256 x F) from every eligible SBE 911plus .hex cast in the local pinned
# R2R bags and emit one little-endian uint32 sample per cast (local files only).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="r2r_sbe911plus_ctd_sbe3_temperature_frequency_x256_u32"
SERIES_ID="sbe3_primary_temperature_frequency_x256_u32"
BAG_DIR="$DATA_ROOT/downloads/$DATASET_ID/bags"
SAMPLE_DIR="$DATA_ROOT/samples/$DATASET_ID"
INDEX_DIR="$DATA_ROOT/index/$DATASET_ID"
FILTER_DIR="$DATA_ROOT/filtered/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

[[ -f "$DATA_ROOT/downloads/$DATASET_ID/validation.tsv" ]] || { echo "run download.sh first" >&2; exit 1; }
if grep -v -P '^cruise_id\t' "$DATA_ROOT/downloads/$DATASET_ID/validation.tsv" | grep -v -P '\tOK ' >/dev/null; then
  echo "validation.tsv reports failed bags; re-run download.sh" >&2; exit 1
fi

rm -rf "$SAMPLE_DIR" "$INDEX_DIR" "$FILTER_DIR"
mkdir -p "$SAMPLE_DIR/$SERIES_ID" "$INDEX_DIR" "$FILTER_DIR"

python3 -I "$RECIPE_DIR/scripts/t_build.py" \
  --bag-dir "$BAG_DIR" --sources "$RECIPE_DIR/sources.tsv" \
  --out-dir "$SAMPLE_DIR/$SERIES_ID" --index "$INDEX_DIR/samples.jsonl" \
  --decisions "$FILTER_DIR/cast_decisions.tsv" --jobs "${BUILD_JOBS:-6}"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
