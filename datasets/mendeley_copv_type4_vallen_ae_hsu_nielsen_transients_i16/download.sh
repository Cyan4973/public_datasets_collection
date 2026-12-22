#!/usr/bin/env bash
# Fetch only what the recipe needs from the Mendeley Data whole-dataset zip
# ndwr9vb53p v2 (325,735,581 bytes, single-part S3 ETag = MD5
# f8f7b055bcb7cf8a180ecf6b41a076cd):
#   - the API JSON record (identity, DOI, CC BY 4.0 licence evidence),
#   - the central directory + EOCD (bytes 325697830-325735580, 37,751 B),
#   - one contiguous span (bytes 109693621-160972159, 51,278,539 B) that holds
#     all 40 'Vallen files/*.tradb' members (plus ~1.6 MB of interleaved
#     *.pridb members, which build ignores).
# The h5/mat "processed and filtered" copies are never fetched.
# The public-api/zip URL 302-redirects to a presigned S3 URL that expires
# after 300 s, so every (resumed) range request re-resolves the redirect.
set -euo pipefail

DATASET_ID="mendeley_copv_type4_vallen_ae_hsu_nielsen_transients_i16"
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

API_URL="https://data.mendeley.com/public-api/datasets/ndwr9vb53p?version=2"
ZIP_URL="https://data.mendeley.com/public-api/zip/ndwr9vb53p/download/2"
S3_PREFIX="https://prod-dcd-datasets-cache-zipfiles.s3.eu-west-1.amazonaws.com/ndwr9vb53p-2.zip?"
OUTER_SIZE=325735581
OUTER_ETAG='"f8f7b055bcb7cf8a180ecf6b41a076cd"'
CD_OFFSET=325697830
SPAN_FIRST=109693621
SPAN_LAST=160972159
SPAN_SHA256="fe97e5177b7edd7f38095dfb387455144a3f6cfc2a8f4a8966835fadc683edee"
CD_SHA256="bf5f04caeb110ebfa4edc017cde42db79e5b6ae0d0d584fa6faa0becab62bac2"
SPAN="$DL/ndwr9vb53p-2_bytes_${SPAN_FIRST}-${SPAN_LAST}.bin"
TAIL="$DL/ndwr9vb53p-2_central_directory.bin"
API_JSON="$DL/dataset_ndwr9vb53p_v2.json"
UA="openzl-public-datasets-collection/1.0 ($DATASET_ID)"

# 1. dataset metadata (licence evidence, identity)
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

# 2. central directory + EOCD
if [ ! -f "$TAIL" ] || [ "$(sha256sum "$TAIL" | cut -d' ' -f1)" != "$CD_SHA256" ]; then
  rm -f "$TAIL"
  fetch_range "$TAIL" "$CD_OFFSET" $((OUTER_SIZE - 1))
fi
if [ "$(sha256sum "$TAIL" | cut -d' ' -f1)" != "$CD_SHA256" ]; then
  echo "central directory SHA-256 mismatch; removing"; rm -f "$TAIL"; exit 1
fi
echo "central_directory bytes=$(stat -c %s "$TAIL") sha256 ok"

# 3. the contiguous span holding the 40 .tradb members
if [ ! -f "$SPAN" ] || [ "$(stat -c %s "$SPAN")" -ne $((SPAN_LAST - SPAN_FIRST + 1)) ]; then
  rm -f "$SPAN"
  fetch_range "$SPAN" "$SPAN_FIRST" "$SPAN_LAST"
fi
echo "member_span bytes=$(stat -c %s "$SPAN")"

# 4. semantic validation: licence/identity, central directory vs members.tsv,
#    span SHA-256, per-member inflate + CRC32 + SHA-256 + SQLite magic
rc=0
python3 -I -B "$RECIPE_DIR/scripts/copv.py" validate-download --download-dir "$DL" --span-sha256 "$SPAN_SHA256" || rc=$?
if [ "$rc" -eq 3 ]; then
  echo "member span failed validation; removing it so the next run refetches it"
  rm -f "$SPAN"
  exit 1
elif [ "$rc" -ne 0 ]; then
  echo "validation failed (rc=$rc)"
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID"
