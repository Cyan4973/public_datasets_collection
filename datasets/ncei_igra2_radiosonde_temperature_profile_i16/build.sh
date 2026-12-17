#!/usr/bin/env bash
# Decode the downloaded IGRA2 station zips (local files only) into one
# little-endian int16 temperature sample per station plus a uint16
# per-sounding count auxiliary, and write index/<id>/samples.jsonl.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ncei_igra2_radiosonde_temperature_profile_i16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/igra2.py" build --data-root "$DATA_ROOT" \
  --stations "$RECIPE_DIR/stations.tsv" --manifest "$RECIPE_DIR/manifest.toml" \
  --pins "$RECIPE_DIR/pins.tsv"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
