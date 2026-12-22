#!/usr/bin/env bash
# Fetch only the Gait_rawdata_c3d.zip member (bytes 0-339154413) and the
# central directory of the Mendeley Data whole-dataset zip svx74xcrjr v3.
# The public-api/zip URL redirects to a signed S3 URL that expires after 300 s,
# so every (resumed) range request re-resolves the redirect first.
set -euo pipefail

DATASET_ID="mendeley_horst_gait_kistler_forceplate_fz_adc_i16"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$DL" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

API_URL="https://data.mendeley.com/public-api/datasets/svx74xcrjr?version=3"
ZIP_URL="https://data.mendeley.com/public-api/zip/svx74xcrjr/download/3"
S3_PREFIX="https://prod-dcd-datasets-cache-zipfiles.s3.eu-west-1.amazonaws.com/svx74xcrjr-3.zip?"
OUTER_SIZE=717134623
OUTER_ETAG='"11ab4118f2a539ad8932ffe853cb3007-137"'
CD_OFFSET=717134262
PREFIX_SIZE=339154414
PREFIX="$DL/svx74xcrjr-3_bytes_0-339154413.bin"
TAIL="$DL/svx74xcrjr-3_central_directory.bin"
API_JSON="$DL/dataset_svx74xcrjr_v3.json"
UA="openzl-public-datasets-collection/1.0 ($DATASET_ID)"

# 1. dataset metadata (license evidence, identity)
curl -fsS --retry 5 --retry-delay 5 --max-time 120 -A "$UA" -o "$API_JSON.part" "$API_URL"
mv "$API_JSON.part" "$API_JSON"
echo "metadata bytes=$(stat -c %s "$API_JSON")"

resolve() {
  local url
  url="$(curl -fsS --retry 5 --retry-delay 5 --max-time 60 -A "$UA" -o /dev/null -w '%{redirect_url}' "$ZIP_URL")"
  case "$url" in
    "$S3_PREFIX"*) printf '%s' "$url" ;;
    *) echo "unexpected redirect target: ${url:0:120}" >&2; return 1 ;;
  esac
}

# fetch_range <dest> <first> <last_inclusive>; appends to <dest>.part with manual resume
fetch_range() {
  local dest="$1" first="$2" last="$3"
  local want=$((last - first + 1))
  local part="$dest.part" chunk="$dest.chunk" hdr="$dest.hdr"
  local attempt=0 have url code
  touch "$part"
  while :; do
    have=$(stat -c %s "$part")
    if [ "$have" -eq "$want" ]; then break; fi
    if [ "$have" -gt "$want" ]; then echo "overlong $part ($have > $want); removing"; rm -f "$part"; touch "$part"; continue; fi
    attempt=$((attempt + 1))
    if [ "$attempt" -gt 60 ]; then echo "giving up on $dest after 60 attempts"; exit 1; fi
    if ! url="$(resolve)"; then sleep 10; continue; fi
    rm -f "$chunk" "$hdr"
    echo "[$(date -Is)] range $((first + have))-$last attempt=$attempt have=$have/$want"
    code="$(curl -sS -A "$UA" --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
      -r "$((first + have))-$last" -D "$hdr" -o "$chunk" -w '%{http_code}' "$url" || true)"
    if [ "$code" != "206" ] || [ ! -s "$chunk" ]; then
      echo "http=$code; retrying"; rm -f "$chunk"; sleep 10; continue
    fi
    if ! grep -qi "^content-range: bytes $((first + have))-[0-9]*/$OUTER_SIZE" "$hdr"; then
      echo "unexpected Content-Range: $(grep -i '^content-range' "$hdr" || true)"; rm -f "$chunk"; exit 1
    fi
    if ! grep -qi "^etag: $OUTER_ETAG" "$hdr"; then
      echo "S3 object ETag changed: $(grep -i '^etag' "$hdr" || true)"; rm -f "$chunk"; exit 1
    fi
    cat "$chunk" >> "$part"
    rm -f "$chunk"
  done
  rm -f "$hdr"
  mv "$part" "$dest"
}

# 2. central directory + EOCD (361 bytes)
if [ ! -f "$TAIL" ] || [ "$(stat -c %s "$TAIL")" -ne $((OUTER_SIZE - CD_OFFSET)) ]; then
  rm -f "$TAIL"
  fetch_range "$TAIL" "$CD_OFFSET" $((OUTER_SIZE - 1))
fi
echo "central_directory bytes=$(stat -c %s "$TAIL")"

# 3. Gait_rawdata_c3d.zip member: local header + deflate data + data descriptor
if [ ! -f "$PREFIX" ] || [ "$(stat -c %s "$PREFIX")" -ne "$PREFIX_SIZE" ]; then
  rm -f "$PREFIX"
  fetch_range "$PREFIX" 0 $((PREFIX_SIZE - 1))
fi
echo "member_prefix bytes=$(stat -c %s "$PREFIX")"

# 4. semantic validation: license, outer central directory, member CRC32 after inflation
rc=0
python3 -I -B "$RECIPE_DIR/scripts/horst.py" validate-download --data-root "$DATA_ROOT" --download-dir "$DL" || rc=$?
if [ "$rc" -eq 3 ]; then
  echo "member prefix failed CRC/layout validation; removing it so the next run refetches it"
  rm -f "$PREFIX"
  exit 1
elif [ "$rc" -ne 0 ]; then
  echo "validation failed (rc=$rc)"
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID"
