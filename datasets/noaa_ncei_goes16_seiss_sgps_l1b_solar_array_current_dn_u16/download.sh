#!/usr/bin/env bash
# Download the 275 pinned GOES-16 SEISS SGPS L1b daily NetCDF4 files (every
# 7th UTC day from 2020-01-01 to 2025-04-02) from NOAA NCEI's public HTTPS
# archive.  Anonymous access only.
#   1. one-byte liveness probe (HDF5 signature byte)
#   2. re-fetch the monthly directory listings and confirm every pinned
#      filename is still listed (fails if a file was renamed / reprocessed)
#   3. resumable curl passes into .part files, promoted only at the pinned
#      byte size (and pinned SHA-256 where files.tsv lists one)
#   4. full semantic decode of every file (HDF5 signature, checksums,
#      solar_array_current datatype/shape/filters/attributes, G16 globals,
#      product_time inside the UTC day, channel-group-1 label)
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="noaa_ncei_goes16_seiss_sgps_l1b_solar_array_current_dn_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
INVENTORY="$RECIPE_DIR/files.tsv"
PY="$RECIPE_DIR/scripts/sgps_sac.py"
BASE_URL="https://data.ngdc.noaa.gov/platforms/solar-space-observing-satellites/goes/goes16/l1b/seis-l1b-sgps"
UA="openzl-public-datasets-goes16-sgps/1.0"
MAX_PASSES=6

mkdir -p "$DOWNLOAD_DIR/daily" "$DOWNLOAD_DIR/listings" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 "$RECIPE_DIR/scripts/selftest_sgps_sac.py"

# 1. Liveness: one-byte range GET of the first pinned file.
first="$(awk -F'\t' 'NR==2 {print $2}' "$INVENTORY")"
stamp="${first#*_d}"
probe="$(curl --fail --silent --show-error --location --max-time 60 --retry 3 \
  --user-agent "$UA" --range 0-0 "$BASE_URL/${stamp:0:4}/${stamp:4:2}/$first" | od -An -tx1 | tr -d ' \n')"
if [ "$probe" != "89" ]; then
  echo "FATAL: liveness probe did not return the HDF5 signature byte (got '$probe')" >&2
  exit 1
fi
echo "liveness ok ($first)"

# 2. Monthly listings (small HTML pages): every pinned file must still be listed.
for key in $(python3 "$PY" months); do
  curl --fail --silent --show-error --location --max-time 120 --retry 5 --retry-delay 5 \
    --user-agent "$UA" -o "$DOWNLOAD_DIR/listings/$key.html" "$BASE_URL/${key:0:4}/${key:4:2}/"
done
python3 "$PY" check-listings --listings "$DOWNLOAD_DIR/listings" --inventory "$INVENTORY"

# 3. Resumable transfer passes.
CONFIG="$DOWNLOAD_DIR/curl_daily.cfg"
for pass in $(seq 1 "$MAX_PASSES"); do
  python3 "$PY" plan --inventory "$INVENTORY" --downloads "$DOWNLOAD_DIR" --config "$CONFIG"
  pending="$(grep -c '^url = ' "$CONFIG" || true)"
  if [ "$pending" = "0" ]; then
    echo "all files complete after pass=$pass"
    break
  fi
  echo "[$(date -Is)] pass=$pass fetching=$pending"
  curl --fail --silent --show-error --location \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
    --continue-at - --parallel --parallel-max 4 \
    --user-agent "$UA" --config "$CONFIG" || echo "curl reported failures on pass=$pass; revalidating"
done
python3 "$PY" plan --inventory "$INVENTORY" --downloads "$DOWNLOAD_DIR" --config "$CONFIG"
if [ "$(grep -c '^url = ' "$CONFIG" || true)" != "0" ]; then
  echo "FATAL: downloads still incomplete after $MAX_PASSES passes" >&2
  exit 1
fi
rm -f "$CONFIG"

# 4. Semantic check: every file must decode to a valid solar_array_current day.
python3 "$PY" check-downloads --inventory "$INVENTORY" --downloads "$DOWNLOAD_DIR"
echo "total_bytes=$(du -sb "$DOWNLOAD_DIR/daily" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
