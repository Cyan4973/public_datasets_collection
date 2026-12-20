#!/usr/bin/env bash
# Build float32 FRP samples (one per qualifying country-year CSV) from the
# locally downloaded FIRMS MODIS yearly zips. Uses only local files.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="nasa_firms_modis_c61_country_fire_radiative_power_f32"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$REPO_ROOT/$DATA_DIR" ;; esac
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_dir=$DATA_DIR"

while IFS=$'\t' read -r year zip_bytes zip_md5 _rest; do
  [ "$year" = "year" ] && continue
  z="$DATA_DIR/downloads/$DATASET_ID/modis_${year}_all_countries.zip"
  [ -s "$z.validated" ] && [ "$(cat "$z.validated")" = "$zip_md5" ] || {
    echo "FATAL: $z is missing or was not validated by download.sh" >&2; exit 1; }
done < "$RECIPE_DIR/scripts/resources.tsv"

python3 -I "$RECIPE_DIR/scripts/build_frp.py" "$RECIPE_DIR" "$DATA_DIR"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
