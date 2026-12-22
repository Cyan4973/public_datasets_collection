#!/usr/bin/env bash
# Download the 18 pinned CCRS MODIS Snow_GrainSize_1.0km 10-day composite
# GeoTIFFs (s3://ccrs-modis-albedo, anonymous HTTPS, ca-central-1).
#
#  1. rights: the AWS Open Data Registry entry ccrsmodisalbedo.yaml must still
#     declare "Creative Commons BY 4.0";
#  2. listing: one anonymous ListObjectsV2 page per selected year; every pinned
#     key must still be listed with the same ETag and size (the producer
#     reprocesses v1.2.x semi-annually; a changed object fails loudly);
#  3. payload: each whole file (~12-19 MB) with resumable curl into a .part
#     file, then: exact size, S3 multipart ETag recomputed locally (MD5 of the
#     8 MiB part MD5s; this is a full-content check), classic little-endian
#     TIFF whose IFD 0 is 5700x4800 int16 ZSTD/Predictor-2 512x512 tiles with
#     band name MODIS_Snow_GrainSize_1000m. Only then is it renamed.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ccrs_modis_canada_snow_grain_size_1km_um_i16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
TIF_DIR="$DOWNLOAD_DIR/tif"
META_DIR="$DOWNLOAD_DIR/meta"
mkdir -p "$LOG_DIR" "$TIF_DIR" "$META_DIR"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

export PYTHONDONTWRITEBYTECODE=1
COG="$RECIPE_DIR/scripts/ccrs_cog.py"
PLAN="$RECIPE_DIR/sources.tsv"
BUCKET="https://ccrs-modis-albedo.s3.ca-central-1.amazonaws.com"
REGISTRY_URL="https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/ccrsmodisalbedo.yaml"
EXPECTED_FILES=18
UA="openzl-public-datasets/1.0 ($DATASET_ID)"

python3 -I "$COG" selftest

# ---- 1. rights ---------------------------------------------------------------
curl -fsSL --retry 5 --retry-all-errors --retry-delay 5 --connect-timeout 30 --max-time 120 \
  -A "$UA" -o "$META_DIR/ccrsmodisalbedo.yaml.part" "$REGISTRY_URL"
python3 -I "$RECIPE_DIR/scripts/build_samples.py" check-rights "$META_DIR/ccrsmodisalbedo.yaml.part"
mv "$META_DIR/ccrsmodisalbedo.yaml.part" "$META_DIR/ccrsmodisalbedo.yaml"

# ---- 2. listing --------------------------------------------------------------
n_items="$(tail -n +2 "$PLAN" | grep -c .)"
if [ "$n_items" -ne "$EXPECTED_FILES" ]; then
  echo "FATAL: plan has $n_items rows, expected $EXPECTED_FILES" >&2
  exit 1
fi
for y in $(tail -n +2 "$PLAN" | cut -f3 | cut -d/ -f1 | sort -u); do
  curl -fsS --retry 5 --retry-all-errors --retry-delay 5 --connect-timeout 30 --max-time 120 \
    -A "$UA" -o "$META_DIR/list_$y.xml.part" "$BUCKET/?list-type=2&prefix=$y/Terra_MODIS_Snow_GrainSize"
  mv "$META_DIR/list_$y.xml.part" "$META_DIR/list_$y.xml"
done
python3 -I "$RECIPE_DIR/scripts/build_samples.py" check-listing "$PLAN" "$META_DIR"
cp "$PLAN" "$DOWNLOAD_DIR/sources.tsv"

# ---- 3. payload --------------------------------------------------------------
fetched=0
cached=0
while IFS=$'\t' read -r order cdate key etag size lastmod; do
  [ "$order" != "order_index" ] || continue
  name="$(basename "$key")"
  out="$TIF_DIR/$name"
  if [ "${FORCE_DOWNLOAD:-0}" != "1" ] && [ -s "$out" ] \
      && python3 -I "$COG" check "$out" "$etag" "$size" > /dev/null 2>&1; then
    cached=$((cached + 1))
    echo "cache_hit $name"
    continue
  fi
  rm -f "$out"
  ok=0
  for attempt in 1 2 3; do
    if [ -f "$out.part" ] && [ "$(stat -c %s "$out.part")" -gt "$size" ]; then
      rm -f "$out.part"
    fi
    if curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors --connect-timeout 30 \
        --speed-limit 1024 --speed-time 120 -A "$UA" -o "$out.part" "$BUCKET/$key"; then
      if python3 -I "$COG" check "$out.part" "$etag" "$size"; then
        mv "$out.part" "$out"
        ok=1
        break
      fi
      echo "WARN: payload check failed for $name (attempt $attempt); refetching from scratch" >&2
      rm -f "$out.part"
    else
      echo "WARN: curl failed for $name (attempt $attempt); will resume" >&2
    fi
    sleep 5
  done
  if [ "$ok" != "1" ]; then
    echo "FATAL: could not obtain a valid $name (rerun to resume)" >&2
    exit 1
  fi
  fetched=$((fetched + 1))
  echo "validated $name order=$order composite=$cdate bytes=$size etag=$etag"
done < "$PLAN"

# ---- receipts ------------------------------------------------------------------
receipts="$DOWNLOAD_DIR/download_receipts.tsv"
printf 'key\tsize_bytes\tetag\tsha256\n' > "$receipts.tmp"
count=0
total=0
while IFS=$'\t' read -r order cdate key etag size lastmod; do
  [ "$order" != "order_index" ] || continue
  f="$TIF_DIR/$(basename "$key")"
  printf '%s\t%s\t%s\t%s\n' "$key" "$size" "$etag" "$(sha256sum "$f" | cut -d ' ' -f1)" >> "$receipts.tmp"
  count=$((count + 1))
  total=$((total + size))
done < "$PLAN"
mv "$receipts.tmp" "$receipts"
present="$(find "$TIF_DIR" -maxdepth 1 -type f -name '*.tif' | wc -l | tr -d ' ')"
on_disk="$(find "$TIF_DIR" -maxdepth 1 -type f -name '*.tif' -printf '%s\n' | awk '{s += $1} END {print s + 0}')"
if [ "$present" -ne "$count" ] || [ "$on_disk" -ne "$total" ]; then
  echo "FATAL: expected $count files / $total bytes, found $present files / $on_disk bytes" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count fetched=$fetched cached=$cached bytes=$total"
