#!/usr/bin/env bash
# Fetch the Mendeley Data record v43hmbwxpm (version 2, CC BY 4.0):
#   - the dataset API JSON (DOI, licence, per-file sha256 = validation pins),
#   - the whole-dataset zip v43hmbwxpm-2.zip (799,407,431 bytes, 60 MAT files).
# The per-file public-files URLs are Cloudflare-challenged, so the single zip is
# the only anonymous bulk path. public-api/zip answers 302 to a presigned S3 URL
# that expires after ~300 s, so every (resumed) attempt re-resolves the redirect
# and continues the .part file with an explicit byte range.
set -euo pipefail

DATASET_ID="mendeley_uottawa_bearing_varspeed_encoder_pulse_voltage_f64"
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

API_URL="https://data.mendeley.com/public-api/datasets/v43hmbwxpm"
ZIP_URL="https://data.mendeley.com/public-api/zip/v43hmbwxpm/download/2"
S3_PREFIX="https://prod-dcd-datasets-cache-zipfiles.s3.eu-west-1.amazonaws.com/v43hmbwxpm-2.zip?"
ZIP_SIZE=799407431
ZIP_ETAG='"1a3301b87c51218ad7aa8e70cf1961d6-153"'
ZIP="$DL/v43hmbwxpm-2.zip"
API_JSON="$DL/dataset_v43hmbwxpm.json"
UA="openzl-public-datasets-collection/1.0 ($DATASET_ID)"

# 1. dataset metadata (licence evidence, identity, per-file sha256)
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

# 2. whole zip, resumable across expiring presigned URLs
if [ ! -f "$ZIP" ]; then
  PART="$ZIP.part"; HDR="$ZIP.hdr"
  touch "$PART"
  attempt=0
  while :; do
    have=$(stat -c %s "$PART")
    [ "$have" -eq "$ZIP_SIZE" ] && break
    if [ "$have" -gt "$ZIP_SIZE" ]; then echo "overlong $PART ($have); restarting"; : > "$PART"; continue; fi
    attempt=$((attempt + 1))
    [ "$attempt" -le 80 ] || { echo "giving up after 80 attempts"; exit 1; }
    url="$(resolve)" || { sleep 15; continue; }
    echo "[$(date -Is)] range $have-$((ZIP_SIZE - 1)) attempt=$attempt"
    rm -f "$HDR"
    curl -sS -A "$UA" --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
      -r "$have-" -D "$HDR" -o - "$url" 2>>"$LOG_DIR/curl_stderr.log" >> "$PART" || true
    # last status line (a proxy may prepend "HTTP/1.1 200 Connection established")
    code="$(grep -E '^HTTP/' "$HDR" 2>/dev/null | tail -n 1 | awk '{print $2}' || true)"
    if [ "$code" != "206" ] \
       || ! grep -qi "^content-range: bytes $have-$((ZIP_SIZE - 1))/$ZIP_SIZE" "$HDR" \
       || ! grep -qi "^etag: $ZIP_ETAG" "$HDR"; then
      echo "bad response http=$code $(grep -iE '^(content-range|etag):' "$HDR" 2>/dev/null | tr -d '\r' | tr '\n' ' '); truncating to $have"
      truncate -s "$have" "$PART"
      if grep -qi '^etag:' "$HDR" 2>/dev/null && ! grep -qi "^etag: $ZIP_ETAG" "$HDR"; then
        echo "upstream zip object changed (ETag); refusing to mix versions"; rm -f "$PART" "$HDR"; exit 1
      fi
      sleep 10
      continue
    fi
    echo "now $(stat -c %s "$PART")/$ZIP_SIZE bytes"
  done
  rm -f "$HDR"
  mv "$PART" "$ZIP"
fi
echo "zip bytes=$(stat -c %s "$ZIP")"

# 3. semantic validation: API identity/licence/pins, central directory,
#    per-member CRC-32 + publisher SHA-256 + MAT v5 header
rc=0
python3 -I -B "$RECIPE_DIR/scripts/uottawa.py" validate-download "$DL" "$RECIPE_DIR/scripts/members.tsv" || rc=$?
if [ "$rc" -eq 3 ]; then
  echo "zip failed validation; removing it so the next run refetches it"
  rm -f "$ZIP"
  exit 1
elif [ "$rc" -ne 0 ]; then
  echo "validation failed (rc=$rc)"
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID"
