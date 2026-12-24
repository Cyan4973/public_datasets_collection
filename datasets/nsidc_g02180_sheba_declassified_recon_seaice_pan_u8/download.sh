#!/usr/bin/env bash
# Download the 37 pinned NOAA@NSIDC G02180 (SHEBA Reconnaissance Imagery v1)
# subset GeoTIFFs listed in selection.tsv from the public HTTPS file system
# https://noaadata.apps.nsidc.org/NOAA/G02180/subset/<date>/<date>_subset.tif
# (858,428,478 bytes).  hires/ and thumbnail/ are not fetched.  Anonymous HTTPS
# only; resumable (.part + curl -C -) and stall-bounded, never time-bounded.
# Every file is then size-checked against the pin, its single big-endian IFD is
# validated (8-bit, 1 sample, uncompressed, MinIsBlack, pinned size/layout) and
# fully decoded before it is accepted; a sha256 ledger is written.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="nsidc_g02180_sheba_declassified_recon_seaice_pan_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY="$RECIPE_DIR/scripts/g02180.py"
UA="openzl-public-datasets-nsidc-g02180/1.0"
MAX_PASSES=6
LIVENESS_URL="https://noaadata.apps.nsidc.org/NOAA/G02180/subset/97aug25/97aug25_subset.tif"

mkdir -p "$DOWNLOAD_DIR/files" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$PY" selftest

# Liveness: a 4-byte range GET must return the big-endian TIFF magic 'MM\0*'.
magic="$(curl --fail --silent --show-error --location --max-time 60 --retry 3 \
  --user-agent "$UA" --range 0-3 "$LIVENESS_URL" | od -An -tx1 | tr -d ' \n')"
if [ "$magic" != "4d4d002a" ]; then
  echo "FATAL: liveness probe did not return a big-endian TIFF header (got '$magic')" >&2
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

# Semantic validation of every payload; writes downloads/<id>/sha256.tsv.
python3 -I "$PY" check-downloads --recipe "$RECIPE_DIR" --downloads "$DOWNLOAD_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
