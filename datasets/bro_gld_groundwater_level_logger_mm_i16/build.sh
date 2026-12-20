#!/usr/bin/env bash
# Decode the local seriesAsCsv dossiers into int16 millimetre samples
# (fully assessed tier, hourly logger regime only). Local files only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="bro_gld_groundwater_level_logger_mm_i16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

[[ -s "$DATA_ROOT/downloads/$DATASET_ID/download_manifest.tsv" ]] || {
  echo "download_manifest.tsv missing: run download.sh first" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/bro_gld.py" build \
  --sources "$RECIPE_DIR/sources.tsv" --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
