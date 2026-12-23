#!/usr/bin/env bash
# Decode the locally downloaded big-endian MONTHLY_LAI slabs (pft 0-16, 12
# months) of each pinned CTSM 5.4 surface dataset into one raw little-endian
# float64 sample per model grid (bit-exact byte swap, stored month, pft,
# gridcell order) and write the sample index. Uses only files under
# ${DATA_DIR:-.data}.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="gdex_cesm_ctsm54_surfdata_monthly_lai_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

if [ ! -f "$DOWNLOAD_DIR/DOWNLOAD_OK" ]; then
  echo "FATAL: $DOWNLOAD_DIR/DOWNLOAD_OK missing; run download.sh first" >&2
  exit 1
fi
python3 -I "$RECIPE_DIR/scripts/surfdata_lai.py" selftest
python3 -I "$RECIPE_DIR/scripts/surfdata_lai.py" build \
  --selection "$RECIPE_DIR/selection.tsv" \
  --download-dir "$DOWNLOAD_DIR" \
  --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
