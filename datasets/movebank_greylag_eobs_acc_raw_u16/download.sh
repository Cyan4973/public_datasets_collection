#!/usr/bin/env bash
# Fetch the Movebank Data Repository package doi:10.5441/001/1.1n4d187p
# ("MPIAB training flights of juvenile greylag geese", CC0 1.0):
#   1. DSpace item JSON + bundle listing: dc.rights CC0, DOI, pinned bitstream
#      uuids, names, sizes and MD5s;
#   2. README.txt (license terms, attribute dictionary), pinned size/MD5/SHA-256;
#   3. reference-data.csv (deployment table), pinned size/MD5/SHA-256;
#   4. acc.csv (188,445,394 bytes), resumable, size + published MD5 checked,
#      then fully parsed (header, XYZ, 12.0 Hz, 36 codes 0..4095 per row).
# gps.csv (98 MB) is never requested.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="movebank_greylag_eobs_acc_raw_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY=(python3 -I "$RECIPE_DIR/scripts/eobs_acc.py")
UA="openzl-public-datasets-movebank/1.0"

API="https://datarepository.movebank.org/server/api/core"
ITEM_UUID="bdb9c032-ddb8-4620-b29b-16020ba15023"
ACC_URL="$API/bitstreams/2ac5a397-7bf9-45db-b162-4796916656e5/content"
ACC_SIZE=188445394
ACC_MD5="351c0e9b3ab652ff5cef2b8afad86bc9"
ACC_SHA256="4e9389a08e9334d67971064b60c652db418f48809b9ad90f182b8980f13a8491"
REF_URL="$API/bitstreams/2e5cfcc6-00c0-4577-860d-b8092c67797b/content"
REF_SIZE=39945
REF_MD5="fac3073b6395dc8b7af49fce423b974f"
REF_SHA256="44fec1eef1e2ea5766bddf06e8ce2dcad5aa7c3cd65429652c3fecd91c7171e6"
README_URL="$API/bitstreams/efdbabc6-16ee-4ffb-9a75-25ae2462bbb9/content"
README_SIZE=17543
README_MD5="5040ee26bad8777dbefe8a2ba2b76733"
README_SHA256="b6359391b72a08c9a702db29a47da5baf1e2ad5e6072f8e7f6c7b983031caaae"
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
small_get "$REF_URL" "$DOWNLOAD_DIR/reference-data.csv" 200000
check_pinned "$DOWNLOAD_DIR/reference-data.csv" "$REF_SIZE" "$REF_MD5" "$REF_SHA256"
"${PY[@]}" check-ref "$DOWNLOAD_DIR/reference-data.csv"

# 4. acc.csv (resumable)
acc="$DOWNLOAD_DIR/acc.csv"
if [ -f "$acc" ] && check_pinned "$acc" "$ACC_SIZE" "$ACC_MD5" "$ACC_SHA256"; then
  echo "cache_hit acc.csv"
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
      echo "FATAL: acc.csv incomplete after $MAX_ATTEMPTS attempts ($have of $ACC_SIZE bytes)" >&2
      exit 1
    fi
    echo "[$(date -Is)] fetching acc.csv from offset $have (attempt $attempt)"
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
