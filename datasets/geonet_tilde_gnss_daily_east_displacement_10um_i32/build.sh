#!/usr/bin/env bash
# Build one little-endian int32 sample (10 um units) per kept GeoNet cGNSS
# station from the local Tilde daily east-displacement CSVs. Local files only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="geonet_tilde_gnss_daily_east_displacement_10um_i32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/geonet_gnss.py" selftest
python3 -I "$RECIPE_DIR/scripts/geonet_gnss.py" build \
  --repo-root "$REPO_ROOT" --data-dir "$DATA_DIR" --stations "$RECIPE_DIR/stations.tsv"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
