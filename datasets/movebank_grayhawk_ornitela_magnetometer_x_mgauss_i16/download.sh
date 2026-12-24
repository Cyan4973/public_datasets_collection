#!/usr/bin/env bash
# Fetch the CC0 Movebank Data Repository package doi:10.5441/001/1.664 (Stewart 2026, Gray Hawks,
# Lower Rio Grande Valley, Texas; Ornitela OrniTrack-10/10E GPS-GSM tags, 2020-2026):
#   - DSpace item JSON + bundle listing (license, DOI, pinned bitstream identity)
#   - README.txt and the reference-data CSV (pinned size / MD5 / SHA-256)
#   - the single 239,177,366-byte study CSV (pinned size + published MD5; resumable, stall-bounded)
# Nothing else is requested.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="movebank_grayhawk_ornitela_magnetometer_x_mgauss_i16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY=(python3 -I "$RECIPE_DIR/scripts/grayhawk_mag.py")
UA="openzl-public-datasets-movebank/1.0"
API="https://datarepository.movebank.org/server/api/core"
ITEM="39364640-e673-428e-8d6f-aa728f4f9cba"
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

big_get() {  # big_get <url> <out> <size> <md5> <sha256|"">  (resumable, stall-bounded, no hard time limit)
  local url="$1" out="$2" size="$3" md5="$4" sha="$5" attempt=0 have
  if [ -f "$out" ] && check_pinned "$out" "$size" "$md5" "$sha"; then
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
      echo "curl interrupted; will resume"
      sleep 5
    fi
  done
  if ! check_pinned "$out.part" "$size" "$md5" "$sha"; then
    echo "FATAL: ${out#$DATA_ROOT/} failed pinned checks; partial removed" >&2
    rm -f "$out.part"
    return 1
  fi
  mv "$out.part" "$out"
}

# 1. Live metadata (license, DOI, bitstream identity) -- validated, not byte-pinned.
small_get "$API/items/$ITEM" "$DOWNLOAD_DIR/item.json" 2000000
small_get "$API/items/$ITEM/bundles?embed=bitstreams" "$DOWNLOAD_DIR/bundles.json" 2000000

# 2. README and reference data (byte-pinned).
small_get "$API/bitstreams/5f5fd6cf-4f49-4c28-97f4-10ef7d536b3f/content" "$DOWNLOAD_DIR/README.txt" 100000
check_pinned "$DOWNLOAD_DIR/README.txt" 33963 5f884e426d08eb200e927f13d9e9d851 \
  8e4245bf097e30fd3e0dac5eb1e4dc58313f843b6e1cd09df8b8924aa86dabdc
small_get "$API/bitstreams/5e66bfe1-7851-47e7-8571-ceeea4892329/content" \
  "$DOWNLOAD_DIR/grayhawk_2020-2026-reference-data.csv" 100000
check_pinned "$DOWNLOAD_DIR/grayhawk_2020-2026-reference-data.csv" 46936 a4b854cb0c0aef2a2c7e1fe6394ff3d1 \
  a29b40666cff1895961e0ad79219a4cce2754dee1f507a3787414421a4e6f64d

"${PY[@]}" check-meta --data-root "$DATA_ROOT"

# 3. The study CSV (size + DSpace-published MD5 pinned; SHA-256 recorded in the log).
big_get "$API/bitstreams/e4cea47c-b3e6-40b1-a17f-df8469761cba/content" \
  "$DOWNLOAD_DIR/grayhawk_2020-2026.csv" 239177366 be2ed81cc3e0a4f6c9b46ecb83cbe891 ""

"${PY[@]}" check-csv --data-root "$DATA_ROOT"

du -sb "$DOWNLOAD_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
