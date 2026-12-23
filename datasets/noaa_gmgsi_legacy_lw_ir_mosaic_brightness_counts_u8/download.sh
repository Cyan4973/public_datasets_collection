#!/usr/bin/env bash
# Download the 47 pinned NESDIS GMGSI legacy longwave-IR hourly mosaics
# (GLOBCOMPLIR_nc.YYYYMMDDHH, one per month 2021-07..2025-05, day 15, rotating
# UTC hour) listed in selection.tsv from the public NODD S3 bucket
# noaa-gmgsi-pds (anonymous HTTPS).  Resumable (.part + curl -C -) and
# stall-bounded rather than time-bounded.  Every file is then size-checked,
# MD5-checked against its pinned single-part S3 ETag, and fully decoded
# (HDF5 structure, global attributes, 'data' variable, every chunk inflated,
# every in-grid value an integer in 0..255, degeneracy profile) before it is
# accepted.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="noaa_gmgsi_legacy_lw_ir_mosaic_brightness_counts_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY="$RECIPE_DIR/scripts/gmgsi.py"
UA="openzl-public-datasets-noaa-gmgsi/1.0"
MAX_PASSES=6
LIVENESS_URL="https://noaa-gmgsi-pds.s3.amazonaws.com/GMGSI_LW/2021/07/15/00/GLOBCOMPLIR_nc.2021071500"

mkdir -p "$DOWNLOAD_DIR/files" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$PY" selftest

# Liveness: one-byte range GET must return the HDF5 signature's first byte.
first_byte="$(curl --fail --silent --show-error --location --max-time 60 --retry 3 \
  --user-agent "$UA" --range 0-0 "$LIVENESS_URL" | od -An -tx1 | tr -d ' \n')"
if [ "$first_byte" != "89" ]; then
  echo "FATAL: liveness probe did not return an HDF5 signature byte (got '$first_byte')" >&2
  exit 1
fi

CONFIG="$DOWNLOAD_DIR/curl_files.cfg"
for pass in $(seq 1 "$MAX_PASSES"); do
  python3 -I "$PY" plan --recipe "$RECIPE_DIR" --downloads "$DOWNLOAD_DIR" --config "$CONFIG"
  pending="$(grep -c '^url = ' "$CONFIG" || true)"
  if [ "$pending" = "0" ]; then
    echo "all pinned files present after pass=$pass"
    break
  fi
  echo "[$(date -Is)] pass=$pass fetching=$pending"
  curl --fail --silent --show-error --location \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
    --continue-at - --parallel --parallel-max 4 \
    --user-agent "$UA" --config "$CONFIG" || echo "curl reported failures on pass=$pass; re-planning"
done
python3 -I "$PY" plan --recipe "$RECIPE_DIR" --downloads "$DOWNLOAD_DIR" --config "$CONFIG"
if [ "$(grep -c '^url = ' "$CONFIG" || true)" != "0" ]; then
  echo "FATAL: downloads still incomplete after $MAX_PASSES passes" >&2
  exit 1
fi
rm -f "$CONFIG"

# Semantic validation of every payload; writes downloads/<id>/md5.tsv.
python3 -I "$PY" check-downloads --recipe "$RECIPE_DIR" --downloads "$DOWNLOAD_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
