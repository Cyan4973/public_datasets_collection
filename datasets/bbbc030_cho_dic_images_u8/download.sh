#!/usr/bin/env bash
# Download the BBBC030 landing page (licence evidence) and the single
# images.zip archive (60 DIC PNGs) from the Broad Bioimage Benchmark
# Collection. ground_truth.zip is deliberately not fetched.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="bbbc030_cho_dic_images_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SCRIPTS="$RECIPE_DIR/scripts"
UA="openzl-public-datasets/1.0"
export PYTHONDONTWRITEBYTECODE=1

ZIP_URL="https://data.broadinstitute.org/bbbc/BBBC030/images.zip"
ZIP_BYTES=51142753
PAGE_URL="https://bbbc.broadinstitute.org/BBBC030"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

size_of() { stat -L -c %s "$1"; }

# 1. Licence evidence: landing page with the CC BY 3.0 statement.
page="$DOWNLOAD_DIR/BBBC030.html"
rm -f "$page.part"
curl --fail --silent --show-error --location \
  --retry 5 --retry-delay 5 --retry-all-errors \
  --max-time 120 --max-filesize 5000000 \
  --user-agent "$UA" --output "$page.part" "$PAGE_URL"
mv "$page.part" "$page"
python3 -I "$SCRIPTS/bbbc030.py" check-license "$page"

# 2. images.zip (51.1 MB), resumable.
zip="$DOWNLOAD_DIR/images.zip"
if [ -f "$zip" ] && [ "$(size_of "$zip")" = "$ZIP_BYTES" ]; then
  echo "cache_hit file=images.zip"
else
  rm -f "$zip"
  part="$zip.part"
  if [ -f "$part" ] && [ "$(size_of "$part")" -gt "$ZIP_BYTES" ]; then
    echo "discarding oversized partial"
    rm -f "$part"
  fi
  curl --fail --location --show-error --silent \
    -C - --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 \
    --max-filesize $((ZIP_BYTES + 1)) \
    --user-agent "$UA" --output "$part" "$ZIP_URL"
  if [ "$(size_of "$part")" != "$ZIP_BYTES" ]; then
    echo "FATAL: images.zip is $(size_of "$part") bytes, expected $ZIP_BYTES; re-run to resume" >&2
    exit 1
  fi
  mv "$part" "$zip"
fi

# Semantic checks: pinned size, central-directory SHA-256 (fixes every
# member's CRC-32/size), exactly images/cho01..cho60.png besides __MACOSX
# resource forks, CRC-32 of every member, valid 1376x1032 8-bit PNG IHDR.
if ! python3 -I "$SCRIPTS/bbbc030.py" check-zip "$zip"; then
  echo "FATAL: images.zip failed validation; removed" >&2
  rm -f "$zip"
  exit 1
fi

echo "[$(date -Is)] download done dataset=$DATASET_ID"
