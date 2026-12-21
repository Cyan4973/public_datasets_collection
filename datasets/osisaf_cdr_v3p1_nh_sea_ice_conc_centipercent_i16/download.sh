#!/usr/bin/env bash
# Fetch the 792 pinned OSI-450-a1 v3.1 NH daily netCDF files listed in
# file_list.tsv (1st/15th of each month, 1988-2020) from the met.no THREDDS
# fileServer, resumably, then decode every file and record its sha256.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="osisaf_cdr_v3p1_nh_sea_ice_conc_centipercent_i16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
FILE_LIST="$RECIPE_DIR/file_list.tsv"
FILE_LIST_SHA256="4e51e7ee648c84844ffa393d48eefa4baf28d47d3063ff3ad5c6eef40857d06d"
PY="$RECIPE_DIR/scripts/osisaf_sic.py"
UA="openzl-public-datasets-osisaf-sic/1.0"
MAX_PASSES=6

mkdir -p "$DOWNLOAD_DIR/nc" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

actual="$(sha256sum "$FILE_LIST" | cut -d' ' -f1)"
if [ "$actual" != "$FILE_LIST_SHA256" ]; then
  echo "FATAL: file_list.tsv sha256 $actual != pinned $FILE_LIST_SHA256" >&2
  exit 1
fi

config="$DOWNLOAD_DIR/curl.cfg"
for pass in $(seq 1 "$MAX_PASSES"); do
  python3 -I "$PY" plan --file-list "$FILE_LIST" --downloads "$DOWNLOAD_DIR" --config "$config"
  pending="$(grep -c '^url = ' "$config" || true)"
  if [ "$pending" = "0" ]; then
    echo "all files present after pass=$pass"
    break
  fi
  echo "[$(date -Is)] pass=$pass fetching=$pending"
  curl --fail --silent --show-error --location \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
    --continue-at - --parallel --parallel-max 6 \
    --user-agent "$UA" --config "$config" || echo "curl reported failures on pass=$pass; revalidating"
done
python3 -I "$PY" plan --file-list "$FILE_LIST" --downloads "$DOWNLOAD_DIR" --config "$config"
if [ "$(grep -c '^url = ' "$config" || true)" != "0" ]; then
  echo "FATAL: files still missing or incomplete after $MAX_PASSES passes" >&2
  exit 1
fi
rm -f "$config"

# Semantic check: every file must be OSI-450-a1 v3.1 (CC BY 4.0) for its date
# and decode to a valid, non-degenerate ice_conc grid; records sha256.tsv.
python3 -I "$PY" check-downloads --file-list "$FILE_LIST" --downloads "$DOWNLOAD_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
