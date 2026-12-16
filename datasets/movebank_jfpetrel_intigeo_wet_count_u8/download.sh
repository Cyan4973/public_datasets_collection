#!/usr/bin/env bash
# Fetch the CC0 Movebank Data Repository package doi:10.5441/001/1.733 (Brooke & Clay 2026,
# Juan Fernandez petrels, Migrate Technology Intigeo C65-SUPER geolocators):
#   - DSpace item JSON + bundle listing (license, DOI, pinned bitstream identity)
#   - README.txt and reference-data.csv (pinned size / MD5 / SHA-256)
#   - the accessory table (wet counts; pinned size + published MD5; resumable)
# The light-levels, twilights and tracks files are different quantities and are NOT requested.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="movebank_jfpetrel_intigeo_wet_count_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY=(python3 -I "$RECIPE_DIR/scripts/wet_count.py")
UA="openzl-public-datasets-movebank/1.0"
API="https://datarepository.movebank.org/server/api/core"
ITEM="ddc6ed49-ebe4-4770-953f-e0a4bd560460"
MAX_ATTEMPTS=30

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

small_get() {  # small_get <url> <out> <max_bytes>
  rm -f "$2.part"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --retry-all-errors \
    --connect-timeout 60 --max-time 300 --max-filesize "$3" --user-agent "$UA" \
    --output "$2.part" "$1" < /dev/null
  mv "$2.part" "$2"
}

check_pinned() {  # check_pinned <file> <size> <md5> <sha256|"">
  local f="$1" size md5 sha
  size="$(stat -c %s "$f")"
  if [ "$size" -ne "$2" ]; then echo "FATAL: $f size $size != $2" >&2; return 1; fi
  md5="$(md5sum "$f" | cut -d' ' -f1)"
  if [ "$md5" != "$3" ]; then echo "FATAL: $f md5 $md5 != $3" >&2; return 1; fi
  sha="$(sha256sum "$f" | cut -d' ' -f1)"
  if [ -n "$4" ] && [ "$sha" != "$4" ]; then echo "FATAL: $f sha256 $sha != $4" >&2; return 1; fi
  echo "pinned ok: ${f#$DATA_ROOT/} size=$size md5=$md5 sha256=$sha"
}

big_get() {  # big_get <url> <out> <size> <md5>  (resumable, stall-bounded, no hard time limit)
  local url="$1" out="$2" size="$3" md5="$4" attempt=0 have
  if [ -f "$out" ] && check_pinned "$out" "$size" "$md5" ""; then
    echo "cache_hit ${out#$DATA_ROOT/}"
    return 0
  fi
  rm -f "$out"
  while :; do
    have=0
    [ -f "$out.part" ] && have="$(stat -c %s "$out.part")"
    if [ "$have" -eq "$size" ]; then break; fi
    if [ "$have" -gt "$size" ]; then echo "oversized partial; restarting"; rm -f "$out.part"; continue; fi
    attempt=$((attempt + 1))
    if [ "$attempt" -gt "$MAX_ATTEMPTS" ]; then
      echo "FATAL: ${out#$DATA_ROOT/} incomplete after $MAX_ATTEMPTS attempts ($have of $size bytes)" >&2
      return 1
    fi
    echo "[$(date -Is)] fetching ${out#$DATA_ROOT/} from offset $have (attempt $attempt)"
    if ! curl --fail --silent --show-error --location -C - --retry 10 --retry-delay 5 \
        --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
        --max-filesize $((size + 4096)) --user-agent "$UA" \
        --output "$out.part" "$url" < /dev/null; then
      echo "curl interrupted (attempt $attempt); resuming"
      sleep $((attempt < 6 ? 5 * attempt : 30))
    fi
  done
  if ! check_pinned "$out.part" "$size" "$md5" ""; then
    rm -f "$out.part"
    return 1
  fi
  mv "$out.part" "$out"
}

# 1. metadata, README, reference data (cheap; validated before the big table)
small_get "$API/items/$ITEM" "$DOWNLOAD_DIR/item.json" 2000000
small_get "$API/items/$ITEM/bundles?embed=bitstreams" "$DOWNLOAD_DIR/bundles.json" 2000000
small_get "$API/bitstreams/4ff76557-0d2d-4efa-b53c-f0df78ab5d02/content" "$DOWNLOAD_DIR/README.txt" 200000
check_pinned "$DOWNLOAD_DIR/README.txt" 22729 7ef06e053d3263a73b31193f0d5f894b \
  bf46d0918debaa1fad097a5ec09d71c43e95af7fef75a1ed4e2e1c6540dd89ba
small_get "$API/bitstreams/5210e913-cc79-4c79-b132-748217403529/content" "$DOWNLOAD_DIR/reference-data.csv" 200000
check_pinned "$DOWNLOAD_DIR/reference-data.csv" 4751 096375708495ea3bd9c20007d87e3fe4 \
  df59746597f13cfb587e2f233833b53116e1e81478e2d70951c1ce17b77b0c23
"${PY[@]}" check-meta --data-root "$DATA_ROOT"

# 2. accessory table (wet counts; resumable)
big_get "$API/bitstreams/f8c00c30-a756-473f-ac3c-20d41976576d/content" "$DOWNLOAD_DIR/accessory.csv" \
  258589640 aa4b98cdbc8798b0afedd49a575ba57b
"${PY[@]}" check-csv --data-root "$DATA_ROOT"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
