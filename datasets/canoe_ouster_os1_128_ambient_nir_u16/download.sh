#!/usr/bin/env bash
# Download the pinned CANOE Ouster OS1-128 lidar scans (427 .bin files of
# exactly 4,980,736 bytes, 2,126,774,272 bytes total) plus the CC BY 4.0
# licence text and the pycanoe format reference, anonymously over HTTPS from
# the canoe-data S3 bucket. The key list and MD5 ETags are pinned in
# scripts/pins.tsv (never the live listing: the bucket may gain sequences).
# Every scan is checked for its exact size, its MD5 and that the column-511
# record timestamp equals the file name (CANOE lidar record array signature).
# Transfers resume from .part files (curl -C -) and abort only on stalls.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="canoe_ouster_os1_128_ambient_nir_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SCRIPTS="$RECIPE_DIR/scripts"
PINS="$SCRIPTS/pins.tsv"
BUCKET="https://canoe-data.s3.us-west-2.amazonaws.com"
LICENSE_URL="https://raw.githubusercontent.com/utiasASRL/pycanoe/main/DATA_LICENSE.md"
REFERENCE_URL="https://raw.githubusercontent.com/utiasASRL/pycanoe/main/DATA_REFERENCE.md"
FILE_SIZE=4980736
UA="openzl-public-datasets-canoe/1.0"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# Pin-list sanity (row count, sizes, byte total, 10 s spacing, unique keys/MD5s).
python3 -I - "$SCRIPTS" <<'PY'
import sys
sys.path.insert(0, sys.argv[1])
import canoe_common as cc
pins = cc.load_pins()
print(f"pins_ok scans={len(pins)} bytes={sum(p['size_bytes'] for p in pins)}")
PY

CURL_OPTS=(--fail --silent --show-error --location
  --retry 10 --retry-delay 5 --retry-all-errors
  --connect-timeout 30 --speed-limit 1024 --speed-time 120
  --user-agent "$UA")

# 1. Licence text (checked for the CC BY 4.0 grant sentence) and the format
#    reference (checked for the lidar record dtype this recipe decodes).
lic="$DOWNLOAD_DIR/DATA_LICENSE.md"
curl "${CURL_OPTS[@]}" --max-filesize 100000 --output "$lic.part" "$LICENSE_URL"
mv "$lic.part" "$lic"
if ! grep -q 'The CANOE dataset is licensed under a Creative Commons Attribution 4.0 International Public License' "$lic"; then
  echo "FATAL: DATA_LICENSE.md no longer states the CC BY 4.0 grant" >&2
  exit 1
fi
echo "license_ok sha256=$(sha256sum "$lic" | awk '{print $1}')"
ref="$DOWNLOAD_DIR/DATA_REFERENCE.md"
curl "${CURL_OPTS[@]}" --max-filesize 1000000 --output "$ref.part" "$REFERENCE_URL"
mv "$ref.part" "$ref"
for pat in '("x", np.float64)' '("y", np.float64)' '("z", np.float64)' '("intensity", np.uint16)' \
           '("timestamp", np.uint64)' '("reflectivity", np.uint16)' '("ambient", np.uint16)'; do
  if ! grep -qF "$pat" "$ref"; then
    echo "FATAL: DATA_REFERENCE.md no longer documents lidar dtype field $pat" >&2
    exit 1
  fi
done
echo "reference_ok sha256=$(sha256sum "$ref" | awk '{print $1}')"

# 2. Pinned lidar scans (resumable).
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
  rm -f "$dest"
  if [ -f "$dest.part" ] && [ "$(stat -c %s "$dest.part")" -ge "$size" ]; then
    rm -f "$dest.part"
  fi
  curl "${CURL_OPTS[@]}" -C - --max-filesize $((FILE_SIZE + 1)) --output "$dest.part" "$BUCKET/$key"
  got="$(stat -c %s "$dest.part")"
  if [ "$got" != "$size" ]; then
    echo "FATAL: $key returned $got bytes, pinned $size" >&2
    rm -f "$dest.part"
    exit 1
  fi
  mv "$dest.part" "$dest"
  fetched=$((fetched + 1))
  if [ $((fetched % 25)) = 0 ]; then echo "[$(date -Is)] fetched=$fetched cached=$cached"; fi
done <"$PINS"
echo "scans fetched=$fetched cached=$cached"

# 3. Semantic validation of every scan (size, MD5, record timestamp signature).
# Invalid files are deleted so a re-run fetches them again.
python3 -I "$SCRIPTS/canoe_build.py" check-download "$DOWNLOAD_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
