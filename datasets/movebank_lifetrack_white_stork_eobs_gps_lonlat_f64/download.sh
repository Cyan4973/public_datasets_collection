#!/usr/bin/env bash
# Fetch the CC0 Movebank Data Repository package doi:10.5441/001/1.v1cs4nn0_2 (Fiedler et al. 2024,
# "LifeTrack White Stork Bavaria" 2014-2023, e-obs solar GPS-acceleration tags):
#   - DSpace item JSON + bundle listing (license, DOI, pinned bitstream identity)
#   - README.txt (pinned size / MD5 / SHA-256; CC0 terms of use and attribute dictionary)
#   - the GPS zip (196,267,588 bytes; pinned size + published MD5; resumable, stall-bounded)
# The five ACC zips (1.8 GB of acceleration bursts) are a different quantity and are NOT requested.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="movebank_lifetrack_white_stork_eobs_gps_lonlat_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY=(python3 -I "$RECIPE_DIR/scripts/stork_gps.py")
UA="openzl-public-datasets-movebank/1.0"
API="https://datarepository.movebank.org/server/api/core"
ITEM="0a3ec70a-967c-432a-99b6-794c4f6b63f0"
MAX_ATTEMPTS=40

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

big_get() {  # big_get <url> <out> <size> <md5> <sha256>  (resumable, stall-bounded, no hard time limit)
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
      echo "curl interrupted (attempt $attempt); resuming"
      sleep $((attempt < 6 ? 5 * attempt : 30))
    fi
  done
  if ! check_pinned "$out.part" "$size" "$md5" "$sha"; then
    rm -f "$out.part"
    return 1
  fi
  mv "$out.part" "$out"
}

# 1. metadata and README (cheap; license/identity validated before the big file)
small_get "$API/items/$ITEM" "$DOWNLOAD_DIR/item.json" 2000000
small_get "$API/items/$ITEM/bundles?embed=bitstreams" "$DOWNLOAD_DIR/bundles.json" 2000000
small_get "$API/bitstreams/73ca4166-b722-4f94-92e3-f7da130991ee/content" "$DOWNLOAD_DIR/README.txt" 200000
check_pinned "$DOWNLOAD_DIR/README.txt" 32405 02a996a27c2e863af2ac88a41d535482 \
  ebbff08bfbf9cfd7ff625449a7b4991c97eb05f4d030cda0be9dcdf699a115ca
"${PY[@]}" check-meta --data-root "$DATA_ROOT"

# 2. GPS zip (resumable), then a full CRC-checked stream + header/row check
big_get "$API/bitstreams/f308f190-7496-413d-9771-2c79f5e5eb35/content" "$DOWNLOAD_DIR/gps.csv.zip" \
  196267588 45adf2ec7b0d89e168ae39c02d8fd655 887071231fc23cf5a138e17206f404bd44bc529ac5bf65d77be70a031d119305
"${PY[@]}" check-zip --data-root "$DATA_ROOT"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
