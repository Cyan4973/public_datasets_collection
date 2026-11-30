#!/usr/bin/env bash
# Stream the local yearly zips and emit one little-endian float32 sap-flux-density sample per probe-depth channel and year (local files only).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="envidat_pfynwald_vpdrought_sapflux_density_f32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

for year in 2024 2025; do
  [[ -s "$DATA_ROOT/downloads/$DATASET_ID/pfynwald_vpdrought_sapflow_10Minutes_$year.zip" ]] || {
    echo "missing local zip for $year; run download.sh first" >&2
    exit 1
  }
done
python3 -I "$RECIPE_DIR/scripts/build_sfd.py" "$DATA_ROOT" "$RECIPE_DIR"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
