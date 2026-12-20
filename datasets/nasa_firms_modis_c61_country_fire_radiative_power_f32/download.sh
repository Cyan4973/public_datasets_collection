#!/usr/bin/env bash
# Download the 17 pinned NASA FIRMS MODIS yearly all-countries zips (2001-2017).
# Each zip is pinned by exact byte size and MD5 (the FIRMS object ETag, verified
# to be the plain MD5 of the object), then structurally validated: central
# directory counts, CSV member names, CRC of every member, the exact 15-column
# MODIS header, and instrument MODIS plus a well-formed version on the first
# data row of every member (non-6.2 members are excluded later by build.sh).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="nasa_firms_modis_c61_country_fire_radiative_power_f32"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$REPO_ROOT/$DATA_DIR" ;; esac
BASE_URL="${FIRMS_COUNTRY_ZIP_BASE:-https://firms.modaps.eosdis.nasa.gov/data/country/zips}"
DOWNLOAD_DIR="$DATA_DIR/downloads/$DATASET_ID"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
RESOURCES="$RECIPE_DIR/scripts/resources.tsv"
UA="openzl-public-datasets-firms-modis-frp/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_dir=$DATA_DIR"

total_bytes=0
while IFS=$'\t' read -r year zip_bytes zip_md5 central_entries csv_members csv_unc; do
  [ "$year" = "year" ] && continue
  name="modis_${year}_all_countries.zip"
  out="$DOWNLOAD_DIR/$name"
  marker="$out.validated"
  url="$BASE_URL/$name"

  if [ -s "$out" ] && [ -s "$marker" ] && [ "$(cat "$marker")" = "$zip_md5" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    actual="$(wc -c < "$out" | tr -d ' ')"
    if [ "$actual" = "$zip_bytes" ]; then
      echo "cache_hit year=$year bytes=$actual md5=$zip_md5"
      total_bytes=$((total_bytes + actual))
      continue
    fi
  fi
  if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
    rm -f "$out" "$out.part" "$marker"
  fi
  rm -f "$marker"

  if [ ! -s "$out" ]; then
    echo "downloading year=$year url=$url expected_bytes=$zip_bytes"
    curl --fail --location --continue-at - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" --output "$out.part" "$url"
    mv "$out.part" "$out"
  fi

  actual="$(wc -c < "$out" | tr -d ' ')"
  if [ "$actual" != "$zip_bytes" ]; then
    echo "FATAL: size mismatch year=$year expected=$zip_bytes actual=$actual (removing file)" >&2
    rm -f "$out"
    exit 1
  fi
  if ! printf '%s  %s\n' "$zip_md5" "$out" | md5sum --check --status; then
    echo "FATAL: MD5 mismatch year=$year expected=$zip_md5 (removing file)" >&2
    rm -f "$out"
    exit 1
  fi
  python3 -I "$RECIPE_DIR/scripts/validate_zip.py" "$out" "$year" "$central_entries" "$csv_members" "$csv_unc"
  printf '%s' "$zip_md5" > "$marker"
  echo "validated year=$year bytes=$actual md5=$zip_md5"
  total_bytes=$((total_bytes + actual))
done < "$RESOURCES"

(cd "$DOWNLOAD_DIR" && sha256sum modis_*_all_countries.zip > SHA256SUMS.local)
echo "local sha256 digests written to $DOWNLOAD_DIR/SHA256SUMS.local"
cat "$DOWNLOAD_DIR/SHA256SUMS.local"
echo "total_download_bytes=$total_bytes"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
