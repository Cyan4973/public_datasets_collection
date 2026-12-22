#!/usr/bin/env bash
# Build little-endian float64 aicen samples from the locally downloaded
# CICE6 restart member prefixes (no network). One sample per monthly restart:
# the whole aicen[ncat=5][nj=320][ni=360] variable in stored C order,
# big-endian NC_DOUBLE byte-swapped to little-endian (bit-exact; no masking,
# clipping or rounding).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="noaa_ufs_ngodas_cice6_restart_category_ice_area_aicen_f64"
PREFIX_DIR="$DATA_ROOT/downloads/$DATASET_ID/prefixes"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

if [ ! -d "$PREFIX_DIR" ]; then
  echo "FATAL: $PREFIX_DIR missing; run download.sh first" >&2
  exit 1
fi
python3 -I "$RECIPE_DIR/scripts/cice_tool.py" build --members "$RECIPE_DIR/members.tsv" \
  --prefix-dir "$PREFIX_DIR" --data-dir "$DATA_ROOT"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
