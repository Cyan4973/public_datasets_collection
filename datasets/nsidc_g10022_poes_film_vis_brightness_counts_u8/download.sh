#!/usr/bin/env bash
# Download the 59 pinned NOAA@NSIDC G10022 ESSA-3/5/7/9 film north-VIS daily
# NetCDF4 files listed in selection.tsv (one per month, 1966-12..1972-11) from
# the public HTTPS file system https://noaadata.apps.nsidc.org/NOAA/G10022/.
# Anonymous HTTPS only; resumable (.part + curl -C -), stall-bounded rather
# than time-bounded.  Every file is then size-checked, sha256-checked where
# pinned, and fully decoded (HDF5 signature, global attributes, pinned
# vis_brightness_raw dataspace, every chunk inflated) before it is accepted.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="nsidc_g10022_poes_film_vis_brightness_counts_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY="$RECIPE_DIR/scripts/g10022.py"
UA="openzl-public-datasets-nsidc-g10022/1.0"
MAX_PASSES=6
LIVENESS_URL="https://noaadata.apps.nsidc.org/NOAA/G10022/1966_12/poes.ESSA-3.film.north.VIS.1966.12.15.nc"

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

# Semantic validation of every payload; writes downloads/<id>/sha256.tsv.
python3 -I "$PY" check-downloads --recipe "$RECIPE_DIR" --downloads "$DOWNLOAD_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
