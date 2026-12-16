#!/usr/bin/env bash
# Download the pinned TII WIM 2014/2015 (GVW > 3,500 kg) per-vehicle archive,
# the TII WIM site list, and the data.gov.ie CKAN package record; validate all.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="tii_wim2014_hgv_axle_load_spacing_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

PACKAGE_URL="https://data.gov.ie/api/3/action/package_show?id=wim-data-2014"
ARCHIVE_URL="https://data.tii.ie/Datasets/WimSensors/wim-2014-gvw-over-3500.zip"
ARCHIVE_BYTES=89256952
SITES_URL="https://data.tii.ie/Datasets/WimSensors/wim-traffic-counters.dat"
SITES_BYTES=1248
UA="openzl-public-datasets-tii-wim/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

small_fetch() {  # url output max_bytes
  rm -f "$2.part"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 180 --max-filesize "$3" --user-agent "$UA" --output "$2.part" "$1"
  mv "$2.part" "$2"
}

small_fetch "$PACKAGE_URL" "$DOWNLOAD_DIR/package_show.json" 5000000
small_fetch "$SITES_URL" "$DOWNLOAD_DIR/wim-traffic-counters.dat" 100000
actual_sites="$(wc -c < "$DOWNLOAD_DIR/wim-traffic-counters.dat" | tr -d ' ')"
[ "$actual_sites" = "$SITES_BYTES" ] || { echo "FATAL: site list is $actual_sites bytes, expected $SITES_BYTES" >&2; exit 1; }

archive="$DOWNLOAD_DIR/wim-2014-gvw-over-3500.zip"
if [ -s "$archive" ] && [ "$(wc -c < "$archive" | tr -d ' ')" = "$ARCHIVE_BYTES" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
  echo "cache_hit archive=$archive"
else
  if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
    rm -f "$archive.part"
  fi
  rm -f "$archive"
  if [ -f "$archive.part" ] && [ "$(wc -c < "$archive.part" | tr -d ' ')" -gt "$ARCHIVE_BYTES" ]; then
    rm -f "$archive.part"
  fi
  # Liveness check: one-byte range GET.
  curl --fail --silent --show-error --location --max-time 60 --range 0-0 \
    --user-agent "$UA" --output /dev/null "$ARCHIVE_URL"
  curl --fail --silent --show-error --location -C - \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 \
    --user-agent "$UA" --output "$archive.part" "$ARCHIVE_URL"
  actual="$(wc -c < "$archive.part" | tr -d ' ')"
  if [ "$actual" != "$ARCHIVE_BYTES" ]; then
    echo "FATAL: archive is $actual bytes, expected $ARCHIVE_BYTES (partial kept for resume)" >&2
    exit 1
  fi
  mv "$archive.part" "$archive"
fi

# Semantic validation: CKAN license/publisher, site list md5, archive md5,
# central-directory member names/sizes/CRC32s, full inflate CRC check, and
# 50-field WIM row layout at the start of every member.
python3 -I "$RECIPE_DIR/scripts/tii_wim.py" check-download --downloads "$DOWNLOAD_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
