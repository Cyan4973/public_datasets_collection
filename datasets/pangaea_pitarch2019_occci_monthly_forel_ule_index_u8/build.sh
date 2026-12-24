#!/usr/bin/env bash
# Build uint8 Forel-Ule monthly global fields from the fetched HDF5 byte ranges
# (local files only). See scripts/fu_h5.py (HDF5 walker, conversion) and
# scripts/fu_build.py.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="pangaea_pitarch2019_occci_monthly_forel_ule_index_u8"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

if [ ! -s "$DATA_ROOT/downloads/$DATASET_ID/chunks.sha256" ]; then
  echo "FATAL: download incomplete (no chunks.sha256); run download.sh first" >&2
  exit 1
fi
python3 -I "$RECIPE_DIR/scripts/fu_h5.py" selftest
python3 -I "$RECIPE_DIR/scripts/fu_build.py" "$DATA_ROOT" "$RECIPE_DIR"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
