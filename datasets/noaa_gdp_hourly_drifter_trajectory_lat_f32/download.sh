#!/usr/bin/env bash
# Download the pinned objects of the NOAA GDP hourly v2.01.1 zarr store (NOAA NODD,
# s3://noaa-oar-hourly-gdp-pds, public anonymous HTTPS) listed in resources.tsv:
#   .zmetadata, rowsize/0, location_type/0, id/0, end_date/0, and the 233 lat + 233 lon
#   chunks (134..458, non-contiguous) that overlap a selected GPS drifter trajectory.
# Total 682,067,924 bytes. Each object is pinned by size and single-part MD5 ETag;
# finished objects are kept across re-runs, partial ones resume (curl -C -).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="noaa_gdp_hourly_drifter_trajectory_lat_f32"
BASE="https://noaa-oar-hourly-gdp-pds.s3.amazonaws.com/latest/gdp-v2.01.1.zarr"
RES="$RECIPE_DIR/resources.tsv"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
ZDIR="$DOWNLOAD_DIR/zarr"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-noaa-gdp-hourly/1.0"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$ZDIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"
[ -s "$RES" ] || { echo "FATAL: missing $RES" >&2; exit 1; }

# liveness: one-byte range GET on the first pinned chunk
curl --fail --silent --show-error --location --max-time 60 --range 0-0 --user-agent "$UA" \
  --output /dev/null "$BASE/lat/134"

md5_of() { md5sum "$1" | cut -d' ' -f1; }

fetch() { # relpath size md5
  local rel="$1" size="$2" md5="$3" out="$ZDIR/$1"
  mkdir -p "$(dirname "$out")"
  if [ -s "$out" ] && [ "$(wc -c < "$out" | tr -d ' ')" = "$size" ] && [ "$(md5_of "$out")" = "$md5" ]; then
    return 0
  fi
  rm -f "$out"
  local attempt
  for attempt in 1 2 3 4 5; do
    if [ -s "$out.part" ] && [ "$(wc -c < "$out.part" | tr -d ' ')" -gt "$size" ]; then rm -f "$out.part"; fi
    if [ -s "$out.part" ] && [ "$(wc -c < "$out.part" | tr -d ' ')" = "$size" ]; then
      if [ "$(md5_of "$out.part")" = "$md5" ]; then mv "$out.part" "$out"; return 0; fi
      rm -f "$out.part"
    fi
    if curl --fail --silent --show-error --location -C - --retry 10 --retry-delay 5 --retry-all-errors \
         --connect-timeout 30 --speed-limit 1024 --speed-time 120 --max-filesize $((size + 4096)) \
         --user-agent "$UA" --output "$out.part" "$BASE/$rel" \
       && [ "$(wc -c < "$out.part" | tr -d ' ')" = "$size" ]; then
      if [ "$(md5_of "$out.part")" = "$md5" ]; then
        mv "$out.part" "$out"
        return 0
      fi
      echo "md5 mismatch for $rel (attempt $attempt); refetching" >&2
      rm -f "$out.part"
    fi
    echo "retry $attempt for $rel" >&2
    sleep $((5 * attempt))
  done
  echo "FATAL: could not fetch $rel" >&2
  return 1
}

total=$(grep -vc -e '^#' -e '^path' "$RES")
count=0
while IFS=$'\t' read -r rel size md5 kind; do
  case "$rel" in path|\#*) continue ;; esac
  fetch "$rel" "$size" "$md5"
  count=$((count + 1))
  if [ $((count % 50)) -eq 0 ] || [ "$count" -eq "$total" ]; then
    echo "[$(date -Is)] fetched $count/$total (last $rel)"
  fi
done < "$RES"

python3 -I "$RECIPE_DIR/scripts/validate_download.py" "$RES" "$DOWNLOAD_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
