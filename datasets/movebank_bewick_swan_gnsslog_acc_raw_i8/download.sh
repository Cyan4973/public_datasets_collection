#!/usr/bin/env bash
# Fetch the Movebank Data Repository package doi:10.5441/001/1.8ms7mm80
# ("Data from: Less is more: on-board lossy compression of accelerometer data
# increases biologging capacity", Bewick's swans, CC0 1.0):
#   1. DSpace item JSON + bundle listing: dc.rights CC0, DOI, pinned bitstream
#      uuids, names, sizes and MD5s;
#   2. README.txt (license terms, attribute dictionary), pinned size/MD5/SHA-256;
#   3. reference-data.csv (10 collar deployments), pinned size/MD5/SHA-256;
#   4. acceleration.csv (102,168,058 bytes), resumable, size + published MD5
#      checked, then fully parsed (header, identities, regime, exact int8 lattice).
# accessory.csv (on-board summary statistics) and gps.csv are never requested.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="movebank_bewick_swan_gnsslog_acc_raw_i8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY=(python3 -I "$RECIPE_DIR/scripts/swan_acc.py")
UA="openzl-public-datasets-movebank/1.0"

API="https://datarepository.movebank.org/server/api/core"
ITEM_UUID="b5d3bdc9-f60b-413d-b92e-377d37dc994f"
ACC_URL="$API/bitstreams/9bf9bc58-f748-41bb-9af4-9c74990420de/content"
ACC_SIZE=102168058
ACC_MD5="b1feaec2453b9e968f915f48ce36239e"
REF_URL="$API/bitstreams/795ab2bd-755d-4627-8649-3a407ac83134/content"
REF_SIZE=1681
REF_MD5="d7e0a49cc1bc4bcf3125dceb061d3e5d"
REF_SHA256="7ef9097be66ccb5debeb20f99558c123ceba1425151a039923af1ae593a0eb29"
README_URL="$API/bitstreams/32fe8527-8bc7-4b39-a221-947d2cefa0fc/content"
README_SIZE=14197
README_MD5="8f6fd1b87dcfa4610b9ca9ad6719e65f"
README_SHA256="f5b6521a7726271472143fa46ec20b0db0612a506c4a5abe317f73d532efae07"
ACC_HEADER='event-id,visible,timestamp,acceleration-axes,acceleration-sampling-frequency-per-axis,accelerations-raw,sensor-type,individual-taxon-canonical-name,tag-local-identifier,individual-local-identifier,study-name'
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

# 4. acceleration.csv (resumable)
acc="$DOWNLOAD_DIR/acceleration.csv"
if [ -f "$acc" ] && check_pinned "$acc" "$ACC_SIZE" "$ACC_MD5" ""; then
  echo "cache_hit acceleration.csv"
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
      echo "FATAL: acceleration.csv incomplete after $MAX_ATTEMPTS attempts ($have of $ACC_SIZE bytes)" >&2
      exit 1
    fi
    echo "[$(date -Is)] fetching acceleration.csv from offset $have (attempt $attempt)"
    if ! curl --fail --silent --show-error --location -C - --retry 10 --retry-delay 5 \
        --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
        --max-filesize $((ACC_SIZE + 4096)) --user-agent "$UA" \
        --output "$acc.part" "$ACC_URL" < /dev/null; then
      echo "curl interrupted (attempt $attempt); resuming"
      sleep $((attempt < 6 ? 5 * attempt : 30))
    fi
  done
  if ! check_pinned "$acc.part" "$ACC_SIZE" "$ACC_MD5" ""; then
    rm -f "$acc.part"
    exit 1
  fi
  mv "$acc.part" "$acc"
fi
first_line="$(head -n 1 "$acc" | tr -d '\r')"
if [ "$first_line" != "$ACC_HEADER" ]; then
  echo "FATAL: acceleration.csv header mismatch: $first_line" >&2
  exit 1
fi
"${PY[@]}" check-acc "$acc"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
