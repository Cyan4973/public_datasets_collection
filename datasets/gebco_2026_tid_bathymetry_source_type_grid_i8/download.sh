#!/usr/bin/env bash
# Download the pinned GEBCO_2026 TID GeoTIFF zip (96,150,976 bytes, all eight
# 90x90-degree tiles) plus the CEDA licence README, then reject semantically
# invalid payloads: zip size/sha256, exact central directory (10 members with
# pinned sizes and CRC32), CRC32 of every member, TIFF tags of the two selected
# tiles, and the TID code set / regime sanity over every selected cell.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="gebco_2026_tid_bathymetry_source_type_grid_i8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE_URL="https://dap.ceda.ac.uk/bodc/gebco/global/gebco_2026"
ZIP_URL="$BASE_URL/type_identifier_grid/geotiff/gebco_2026_tid_geotiff.zip"
README_URL="$BASE_URL/00README_catalogue_and_licence.txt"
ZIP_NAME="gebco_2026_tid_geotiff.zip"
ZIP_BYTES=96150976
# Pinned from the first download (2026-12-21); enforced.
ZIP_SHA256="90720c74c0702fd8763d8eb8a23b1c0c6c024c38fef93742bbccafddba2f307d"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

readme="$DOWNLOAD_DIR/00README_catalogue_and_licence.txt"
curl -fsSL --retry 5 --retry-delay 5 --max-time 120 --max-filesize 100000 \
  -o "$readme.part" "$README_URL"
mv "$readme.part" "$readme"
grep -q "open-government-licence/version/3" "$readme" || { echo "FATAL: licence README no longer cites OGL v3" >&2; exit 1; }
grep -q "GEBCO_2026" "$readme" || { echo "FATAL: licence README does not identify GEBCO_2026" >&2; exit 1; }
echo "licence_readme=ok sha256=$(sha256sum "$readme" | cut -d' ' -f1)"

zip_path="$DOWNLOAD_DIR/$ZIP_NAME"
if [ -f "$zip_path" ] && [ "$(stat -c %s "$zip_path")" != "$ZIP_BYTES" ]; then
  echo "discarding wrong-sized $zip_path"
  rm -f "$zip_path"
fi
if [ ! -f "$zip_path" ]; then
  if [ -f "$zip_path.part" ] && [ "$(stat -c %s "$zip_path.part")" -gt "$ZIP_BYTES" ]; then
    rm -f "$zip_path.part"
  fi
  curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 \
    -o "$zip_path.part" "$ZIP_URL"
  got="$(stat -c %s "$zip_path.part")"
  if [ "$got" != "$ZIP_BYTES" ]; then
    echo "FATAL: zip is $got bytes, expected $ZIP_BYTES" >&2
    exit 1
  fi
  mv "$zip_path.part" "$zip_path"
else
  echo "cache_hit $zip_path"
fi

actual_sha="$(sha256sum "$zip_path" | cut -d' ' -f1)"
echo "zip_sha256=$actual_sha bytes=$ZIP_BYTES"
if [ -n "$ZIP_SHA256" ] && [ "$actual_sha" != "$ZIP_SHA256" ]; then
  echo "FATAL: zip sha256 $actual_sha != pinned $ZIP_SHA256" >&2
  exit 1
fi

python3 -I "$RECIPE_DIR/scripts/gebco_tid.py" check-download --zip "$zip_path"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
