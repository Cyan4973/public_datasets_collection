#!/usr/bin/env bash
# Fetch the acoustic part of Mendeley Data record ztmf3m7h5x (version 6, CC BY 4.0):
#   - the dataset API JSON (DOI, licence, acoustic.zip size + publisher sha256),
#   - bytes 0..46,636,962 of the whole-dataset zip ztmf3m7h5x-6.zip (4,251,933,868 B):
#     exactly the first outer member "<title>/acoustic.zip" (172-byte local header,
#     46,636,775 deflated bytes, 16-byte data descriptor). The other two members
#     (current,temp.zip 1.5 GB, vibration.zip 2.7 GB) are never fetched.
# The per-file public-files URLs are Cloudflare-challenged, so the zip cache is the
# only anonymous path. public-api/zip answers 302 to a presigned S3 URL that expires
# after ~300 s, so every (resumed) attempt re-resolves the redirect and continues the
# .part file with an explicit byte range (206 + Content-Range + ETag checked).
# The prefix is then inflated to acoustic.zip, which must match the publisher
# sha256; the prefix is deleted afterwards.
set -euo pipefail

DATASET_ID="mendeley_kaist_scadas_bearing_microphone_sound_pressure_f64"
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

API_URL="https://data.mendeley.com/public-api/datasets/ztmf3m7h5x"
ZIP_URL="https://data.mendeley.com/public-api/zip/ztmf3m7h5x/download/6"
S3_PREFIX="https://prod-dcd-datasets-cache-zipfiles.s3.eu-west-1.amazonaws.com/ztmf3m7h5x-6.zip?"
ZIP_SIZE=4251933868
ZIP_ETAG='"e0dbfd0f6a9322786a6a5fd04d53d59e-203"'
PREFIX_SIZE=46636963
LAST=$((PREFIX_SIZE - 1))
PREFIX="$DL/ztmf3m7h5x-6.zip.bytes0-$LAST"
ACOUSTIC="$DL/acoustic.zip"
API_JSON="$DL/dataset_ztmf3m7h5x.json"
PY="$RECIPE_DIR/scripts/kaist_mic.py"
UA="openzl-public-datasets-collection/1.0 ($DATASET_ID)"

# 1. dataset metadata (licence evidence, identity, acoustic.zip pins)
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

if [ ! -f "$ACOUSTIC" ]; then
  # 2. byte prefix of the whole-dataset zip, resumable across expiring presigned URLs
  if [ ! -f "$PREFIX" ]; then
    PART="$PREFIX.part"; HDR="$PREFIX.hdr"
    touch "$PART"
    attempt=0
    while :; do
      have=$(stat -c %s "$PART")
      [ "$have" -eq "$PREFIX_SIZE" ] && break
      if [ "$have" -gt "$PREFIX_SIZE" ]; then echo "overlong $PART ($have); restarting"; : > "$PART"; continue; fi
      attempt=$((attempt + 1))
      [ "$attempt" -le 60 ] || { echo "giving up after 60 attempts"; exit 1; }
      url="$(resolve)" || { sleep 15; continue; }
      echo "[$(date -Is)] range $have-$LAST attempt=$attempt"
      rm -f "$HDR"
      curl -sS -A "$UA" --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
        -r "$have-$LAST" -D "$HDR" -o - "$url" 2>>"$LOG_DIR/curl_stderr.log" >> "$PART" || true
      # last status line (a proxy may prepend "HTTP/1.1 200 Connection established")
      code="$(grep -E '^HTTP/' "$HDR" 2>/dev/null | tail -n 1 | awk '{print $2}' || true)"
      if [ "$code" != "206" ] \
         || ! grep -qi "^content-range: bytes $have-$LAST/$ZIP_SIZE" "$HDR" \
         || ! grep -qi "^etag: $ZIP_ETAG" "$HDR"; then
        echo "bad response http=$code $(grep -iE '^(content-range|etag):' "$HDR" 2>/dev/null | tr -d '\r' | tr '\n' ' '); truncating to $have"
        truncate -s "$have" "$PART"
        if grep -qi '^etag:' "$HDR" 2>/dev/null && ! grep -qi "^etag: $ZIP_ETAG" "$HDR"; then
          echo "upstream zip object changed (ETag); refusing to mix versions"; rm -f "$PART" "$HDR"; exit 1
        fi
        sleep 10
        continue
      fi
      echo "now $(stat -c %s "$PART")/$PREFIX_SIZE bytes"
    done
    rm -f "$HDR"
    mv "$PART" "$PREFIX"
  fi
  echo "prefix bytes=$(stat -c %s "$PREFIX") sha256=$(sha256sum "$PREFIX" | cut -d' ' -f1)"

  # 3. inflate the first outer member and validate it (header, deflate end, data
  #    descriptor CRC/sizes, publisher size + sha256, API licence/DOI/version)
  rc=0
  python3 -I -B "$PY" extract-acoustic "$PREFIX" "$ACOUSTIC" "$API_JSON" || rc=$?
  if [ "$rc" -eq 3 ]; then
    echo "prefix failed validation; removing it so the next run refetches it"
    rm -f "$PREFIX" "$ACOUSTIC" "$ACOUSTIC.tmp"
    exit 1
  elif [ "$rc" -ne 0 ]; then
    echo "extraction failed (rc=$rc)"; exit 1
  fi
  rm -f "$PREFIX"
fi
echo "acoustic.zip bytes=$(stat -c %s "$ACOUSTIC") sha256=$(sha256sum "$ACOUSTIC" | cut -d' ' -f1)"

# 4. semantic validation of the local acoustic.zip: publisher sha256 again, inner
#    central directory, every member a MAT v5 file with a valid CRC-32
python3 -I -B -c '
import hashlib, sys
h = hashlib.sha256(open(sys.argv[1], "rb").read()).hexdigest()
sys.exit(0 if h == sys.argv[2] else 3)
' "$ACOUSTIC" "5dd1371ccec00729498e2d151df13593f6400fdced8895481ff6a8a945a5962f" \
  || { echo "acoustic.zip sha256 mismatch; removing it"; rm -f "$ACOUSTIC"; exit 1; }
rc=0
python3 -I -B "$PY" validate-inner "$ACOUSTIC" || rc=$?
if [ "$rc" -ne 0 ]; then
  echo "inner zip validation failed (rc=$rc)"; exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID"
