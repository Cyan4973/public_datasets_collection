#!/usr/bin/env bash
# Fetch the CC0 Movebank Data Repository package doi:10.5441/001/1.81bs0nf7 (Patterson et al. 2022,
# thick-billed murres, Coats Island, Nunavut; Lotek LAT2800S leg-band archival tags, 10 s cadence):
#   - DSpace item JSON + bundle listing (license, DOI, pinned bitstream identity)
#   - the reference-data item JSON (doi:10.5441/001/1.81bs0nf7/5, handle 10255/move.1570)
#   - README.txt and reference-data.csv (pinned size / MD5 / SHA-256)
#   - the four winter-half CSV zips (pinned size + published MD5; resumable, stall-bounded)
# The related track package doi:10.5441/001/1.p1m75qn1 is a different product and is NOT requested.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="movebank_coats_murre_lotek_lat2800_external_temp_centi_i16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY=(python3 -I "$RECIPE_DIR/scripts/murre_temp.py")
UA="openzl-public-datasets-movebank/1.0"
API="https://datarepository.movebank.org/server/api/core"
ITEM="2667cfef-68b0-43b7-9fd7-c6aedddcf936"
REF_ITEM="ff5ef373-0787-40ff-a896-c389dd1e8e42"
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
      echo "curl interrupted (attempt $attempt); resuming"
      sleep $((attempt < 6 ? 5 * attempt : 30))
    fi
  done
  if [ "$(head -c 4 "$out.part" | od -An -tx1 | tr -d ' \n')" != "504b0304" ]; then
    echo "FATAL: ${out#$DATA_ROOT/} is not a zip (bad magic)" >&2
    rm -f "$out.part"
    return 1
  fi
  if ! check_pinned "$out.part" "$size" "$md5" "$sha"; then
    rm -f "$out.part"
    return 1
  fi
  mv "$out.part" "$out"
}

# 1. metadata, README, reference data (cheap; validated before the big files)
small_get "$API/items/$ITEM" "$DOWNLOAD_DIR/item.json" 2000000
small_get "$API/items/$ITEM/bundles?embed=bitstreams" "$DOWNLOAD_DIR/bundles.json" 2000000
small_get "$API/items/$REF_ITEM" "$DOWNLOAD_DIR/reference_item.json" 2000000
small_get "$API/bitstreams/9986af9c-4873-4b3f-ac8d-0a762b41676a/content" "$DOWNLOAD_DIR/README.txt" 200000
check_pinned "$DOWNLOAD_DIR/README.txt" 20341 b71d49fae7ffc74d5e8f0e1ebcbe8d85 \
  7b5efa7a04c99498004ba4463d7eebed9d40a78ffcaa1074ba02348cb76411c4
small_get "$API/bitstreams/5efc726d-31a6-477d-aa4f-df411444efe8/content" "$DOWNLOAD_DIR/reference-data.csv" 200000
check_pinned "$DOWNLOAD_DIR/reference-data.csv" 20756 44fa0b6e73b3ab675b74ac8061d1c7be \
  c1d50c71186b8c73453eb25df592d0e5979ce442ab1b051f66a357f841d303f0
"${PY[@]}" check-meta --data-root "$DATA_ROOT"

# 2. the four winter-half zips (resumable), then CRC-checked full streams + header/row checks.
#    SHA-256 pinned from the first download on 2026-12-21 (DSpace publishes MD5 only).
big_get "$API/bitstreams/bcd21e80-68e7-4d65-9f84-2be7fc83999e/content" \
  "$DOWNLOAD_DIR/part-20180101-20180214.csv.zip" 128636311 e3d22b899acf132b5a5a434d512c6546 \
  d36d2cfe85b23b597b98b7b6b5246bc5b52192560dfdeb7b766c808500644308
big_get "$API/bitstreams/e22cb159-14be-40ad-a11a-934a975c77af/content" \
  "$DOWNLOAD_DIR/part-20180215-20180331.csv.zip" 132703542 777101604568150aec768dbffa16b9d2 \
  22f5570d2864918b610c7eac6063cb3e89b7a074040ba38261bbd15c2192319d
big_get "$API/bitstreams/084b0f1f-c9e5-4f93-b6bd-98b1816de44e/content" \
  "$DOWNLOAD_DIR/part-20190101-20190214.csv.zip" 70077353 eed2bec1ed8f8a10bde103c55ddac6b7 \
  d2ff902e16c2421f5cb7a3fb4b0a3581d9a1c0c12d7b413464eb6746f607db59
big_get "$API/bitstreams/2de38237-f5df-46c3-8e5f-e6a96196d2e7/content" \
  "$DOWNLOAD_DIR/part-20190215-20190331.csv.zip" 71277987 69045982e92fdc538ef3e29a6bdb3d40 \
  d3a7fd1fa58d8330d1e2305de6cf4975e28b23cc7d1dc2f90c2bef2c6a6930fe
"${PY[@]}" check-zip --data-root "$DATA_ROOT"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
