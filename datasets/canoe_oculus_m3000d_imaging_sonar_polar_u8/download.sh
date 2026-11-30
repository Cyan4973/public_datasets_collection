#!/usr/bin/env bash
# Download the pinned CANOE Oculus M3000d sonar frames (567 PNGs, 55,350,785
# bytes) plus the CC BY 4.0 licence text, anonymously over HTTPS from the
# canoe-data S3 bucket. The key list, sizes and MD5 ETags are pinned in
# scripts/pins.tsv (never the live listing: the bucket may gain sequences).
# Every file is checked for its pinned size and MD5, the PNG signature and an
# IHDR of exactly 512x380, 8-bit, colour type 0, non-interlaced.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="canoe_oculus_m3000d_imaging_sonar_polar_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SCRIPTS="$RECIPE_DIR/scripts"
PINS="$SCRIPTS/pins.tsv"
BUCKET="https://canoe-data.s3.us-west-2.amazonaws.com"
LICENSE_URL="https://raw.githubusercontent.com/utiasASRL/pycanoe/main/DATA_LICENSE.md"
UA="openzl-public-datasets-canoe/1.0"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# Pin-list sanity (row count, byte total, 10 s spacing, unique keys/MD5s).
python3 -I - "$SCRIPTS" <<'PY'
import sys
sys.path.insert(0, sys.argv[1])
import canoe_common as cc
pins = cc.load_pins()
print(f"pins_ok frames={len(pins)} bytes={sum(p['size_bytes'] for p in pins)}")
PY

CURL_OPTS=(--fail --silent --show-error --location
  --retry 8 --retry-delay 3 --retry-all-errors
  --connect-timeout 30 --speed-limit 1024 --speed-time 60
  --user-agent "$UA")

# 1. Licence text (evidence; checked for the CC BY 4.0 grant sentence).
lic="$DOWNLOAD_DIR/DATA_LICENSE.md"
curl "${CURL_OPTS[@]}" --max-filesize 100000 --output "$lic.part" "$LICENSE_URL"
mv "$lic.part" "$lic"
if ! grep -q 'The CANOE dataset is licensed under a Creative Commons Attribution 4.0 International Public License' "$lic"; then
  echo "FATAL: DATA_LICENSE.md no longer states the CC BY 4.0 grant" >&2
  exit 1
fi
echo "license_ok sha256=$(sha256sum "$lic" | awk '{print $1}')"

# 2. Pinned sonar frames.
fetched=0
cached=0
while IFS=$'\t' read -r seq key size md5; do
  [ "$seq" = "sequence" ] && continue
  ts="${key##*/}"
  dest="$DOWNLOAD_DIR/$seq/$ts"
  mkdir -p "$DOWNLOAD_DIR/$seq"
  if [ -f "$dest" ] && [ "$(stat -c %s "$dest")" = "$size" ]; then
    cached=$((cached + 1))
    continue
  fi
  rm -f "$dest.part"
  curl "${CURL_OPTS[@]}" --max-filesize 2000000 --output "$dest.part" "$BUCKET/$key"
  got="$(stat -c %s "$dest.part")"
  if [ "$got" != "$size" ]; then
    echo "FATAL: $key returned $got bytes, pinned $size" >&2
    rm -f "$dest.part"
    exit 1
  fi
  mv "$dest.part" "$dest"
  fetched=$((fetched + 1))
  if [ $((fetched % 50)) = 0 ]; then echo "fetched=$fetched cached=$cached"; fi
done <"$PINS"
echo "frames fetched=$fetched cached=$cached"

# 3. Semantic validation of every frame (size, MD5, PNG signature, IHDR).
# Invalid files are deleted so a re-run fetches them again.
python3 -I "$SCRIPTS/canoe_build.py" check-download "$DOWNLOAD_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
