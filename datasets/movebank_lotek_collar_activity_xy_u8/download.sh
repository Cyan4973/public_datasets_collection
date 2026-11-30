#!/usr/bin/env bash
# Fetch the Movebank Data Repository package doi:10.5441/001/1.h0t27719
# ("White-bearded wildebeest in Kenya", Stabach et al. 2020, CC0 1.0):
#   1. DSpace item JSON + bundle listing: dc.rights CC0, DOI, pinned bitstream
#      uuids, names, sizes and MD5s;
#   2. README.txt (license terms, tag-tech-spec = "activity X:Y" definition),
#      pinned size/MD5/SHA-256;
#   3. reference-data.csv (36 Lotek WildCell deployments), pinned size/MD5/SHA-256;
#   4. accessory.csv (192,738,961 bytes), resumable, size + published MD5
#      checked, then fully parsed (header, sensor type, X:Y integers 0..255).
# gps.csv (wildebeest locations) is never requested.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="movebank_lotek_collar_activity_xy_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY=(python3 -I "$RECIPE_DIR/scripts/lotek_activity.py")
UA="openzl-public-datasets-movebank/1.0"

API="https://datarepository.movebank.org/server/api/core"
ITEM_UUID="5b6706c8-e7e5-46e4-82ba-da5a82324298"
ACC_URL="$API/bitstreams/a2675fbc-6c23-43e2-9b67-966e4dd71c77/content"
ACC_SIZE=192738961
ACC_MD5="65db4b9f755de53a784cabeb1a0f1cbb"
ACC_SHA256="8ece871785e4b608ab8b4507dcded18326d37e224c127a47ab4aaa8f29693a7f"
REF_URL="$API/bitstreams/62a3e43e-faa8-4e8e-83b5-93c6204bdc45/content"
REF_SIZE=9770
REF_MD5="9a442ebb35eece154a0dec5fb1c47499"
REF_SHA256="d50a08560975859aa1c137e5842bdf8dba1cdf80d83cfbc1e6b0b0fea7e4d646"
README_URL="$API/bitstreams/e0281ca4-c3da-4571-a499-de967f151c1a/content"
README_SIZE=13782
README_MD5="75ebd9526ffb9ad97ad376e3fb5b4353"
README_SHA256="c9ef3569f8e689a7fb39567a9d055ad13af6221e6610db57530b3f16c9574b3a"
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
  echo "pinned ok: $(basename "$f") size=$size md5=$md5 sha256=$sha"
}

# 1. item metadata and bitstream listing (not byte-pinned: lastModified etc. may change)
small_get "$API/items/$ITEM_UUID" "$DOWNLOAD_DIR/item.json" 2000000
small_get "$API/items/$ITEM_UUID/bundles?embed=bitstreams" "$DOWNLOAD_DIR/bundles.json" 2000000
"${PY[@]}" check-item "$DOWNLOAD_DIR/item.json" "$DOWNLOAD_DIR/bundles.json"

# 2-3. README and reference data
small_get "$README_URL" "$DOWNLOAD_DIR/README.txt" 100000
check_pinned "$DOWNLOAD_DIR/README.txt" "$README_SIZE" "$README_MD5" "$README_SHA256"
"${PY[@]}" check-readme "$DOWNLOAD_DIR/README.txt"
small_get "$REF_URL" "$DOWNLOAD_DIR/reference-data.csv" 100000
check_pinned "$DOWNLOAD_DIR/reference-data.csv" "$REF_SIZE" "$REF_MD5" "$REF_SHA256"
"${PY[@]}" check-ref "$DOWNLOAD_DIR/reference-data.csv"

# 4. accessory.csv (resumable)
acc="$DOWNLOAD_DIR/accessory.csv"
if [ -f "$acc" ] && check_pinned "$acc" "$ACC_SIZE" "$ACC_MD5" "$ACC_SHA256"; then
  echo "cache_hit accessory.csv"
else
  rm -f "$acc"
  attempt=0
  while :; do
    have=0
    [ -f "$acc.part" ] && have="$(stat -c %s "$acc.part")"
    if [ "$have" -eq "$ACC_SIZE" ]; then break; fi
    if [ "$have" -gt "$ACC_SIZE" ]; then echo "oversized partial; restarting"; rm -f "$acc.part"; continue; fi
    attempt=$((attempt + 1))
    if [ "$attempt" -gt "$MAX_ATTEMPTS" ]; then
      echo "FATAL: accessory.csv incomplete after $MAX_ATTEMPTS attempts ($have of $ACC_SIZE bytes)" >&2
      exit 1
    fi
    echo "[$(date -Is)] fetching accessory.csv from offset $have (attempt $attempt)"
    if ! curl --fail --silent --show-error --location -C - --retry 10 --retry-delay 5 \
        --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
        --max-filesize $((ACC_SIZE + 4096)) --user-agent "$UA" \
        --output "$acc.part" "$ACC_URL" < /dev/null; then
      echo "curl interrupted (attempt $attempt); resuming"
      sleep $((attempt < 6 ? 5 * attempt : 30))
    fi
  done
  if ! check_pinned "$acc.part" "$ACC_SIZE" "$ACC_MD5" "$ACC_SHA256"; then
    rm -f "$acc.part"
    exit 1
  fi
  mv "$acc.part" "$acc"
fi
"${PY[@]}" check-acc "$acc"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
