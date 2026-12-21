#!/usr/bin/env bash
# Download the 199 pinned SDO/EVE ESP Level 1 version-008 daily FITS files
# (esp_L1_YYYYDDD_008.fit.gz, the 15th of every month 2010-05..2026-11) from
# LASP's public HTTPS archive, anonymously.  ~2.0 GB total.
#
# Files are fetched one at a time (LASP answers HTTP 429 to request bursts)
# into resumable .part files, promoted only at the pinned byte size (and the
# pinned SHA-256 where files.tsv lists one), then every file is fully decoded
# as a semantic check (FITS structure, ESP_L1/EVE_ESP/VERSION 008 identity,
# CH_30 column name/format/unit, YEAR/DOY = file date, strictly increasing
# TAI time axis).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="sdo_eve_esp_l1_ch30_heii_irradiance_f32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
INVENTORY="$RECIPE_DIR/files.tsv"
PY="$RECIPE_DIR/scripts/esp_ch30.py"
BASE_URL="https://lasp.colorado.edu/eve/data_access/eve_data/products/level1/esp"
UA="openzl-public-datasets-sdo-eve-esp/1.0"
MAX_PASSES=6

mkdir -p "$DOWNLOAD_DIR/daily" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/selftest_esp.py"

# Liveness: one-byte range GET of the first pinned file must return the gzip
# magic byte 0x1f.
first="$(awk -F'\t' 'NR==2 {print $3}' "$INVENTORY")"
first_year="$(awk -F'\t' 'NR==2 {print $2}' "$INVENTORY")"
probe="$(curl --fail --silent --show-error --location --max-time 60 \
  --retry 8 --retry-delay 15 --user-agent "$UA" --range 0-0 \
  "$BASE_URL/$first_year/$first" | od -An -tx1 | tr -d ' \n')"
if [ "$probe" != "1f" ]; then
  echo "FATAL: liveness probe did not return the gzip magic byte (got '$probe')" >&2
  exit 1
fi
echo "liveness ok ($first)"

PENDING="$DOWNLOAD_DIR/pending.tsv"
for pass in $(seq 1 "$MAX_PASSES"); do
  python3 -I "$PY" plan --inventory "$INVENTORY" --downloads "$DOWNLOAD_DIR" --pending "$PENDING"
  pending="$(wc -l < "$PENDING" | tr -d ' ')"
  if [ "$pending" = "0" ]; then
    echo "all files complete after pass=$pass"
    break
  fi
  echo "[$(date -Is)] pass=$pass fetching=$pending"
  while IFS=$'\t' read -r url part; do
    curl --fail --silent --show-error --location \
      --retry 10 --retry-delay 15 --retry-all-errors \
      --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
      --continue-at - --user-agent "$UA" --output "$part" "$url" < /dev/null \
      || echo "curl failed for $url on pass=$pass; will revalidate"
    sleep 1
  done < "$PENDING"
done
python3 -I "$PY" plan --inventory "$INVENTORY" --downloads "$DOWNLOAD_DIR" --pending "$PENDING"
if [ "$(wc -l < "$PENDING" | tr -d ' ')" != "0" ]; then
  echo "FATAL: downloads still incomplete after $MAX_PASSES passes" >&2
  exit 1
fi
rm -f "$PENDING"

# Semantic check: every file must decode as a valid ESP L1 v008 day.
python3 -I "$PY" check-downloads --inventory "$INVENTORY" --downloads "$DOWNLOAD_DIR"
echo "total_bytes=$(du -sb "$DOWNLOAD_DIR/daily" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
