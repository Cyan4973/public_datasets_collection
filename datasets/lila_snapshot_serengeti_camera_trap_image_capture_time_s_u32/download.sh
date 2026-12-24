#!/usr/bin/env bash
# Fetch, anonymously, the two resources of this recipe:
#   1. the LILA BC Snapshot Serengeti dataset page (license evidence: CDLA-Permissive-1.0,
#      checked textually on every run)
#   2. SnapshotSerengeti_S1-11_v2_1.json.zip (188,504,736 bytes; GCS object generation
#      1688053220783444, MD5 bbf087be2ebfe83916a741ed33b53aa6), metadata only, never images.
#      Resumable curl -C - with stall limits (no --max-time); Azure mirror as fallback.
#      Size + MD5 pinned; then the zip must hold exactly the one 5,553,481,285-byte JSON
#      member with the pinned CRC (verified by a full streamed read) and a v2.1 COCO-CT head.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="lila_snapshot_serengeti_camera_trap_image_capture_time_s_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY=(python3 -I "$RECIPE_DIR/scripts/serengeti_times.py")
UA="openzl-public-datasets-lila-serengeti/1.0"

PAGE_URL="https://lila.science/datasets/snapshot-serengeti"
ZIP_NAME="SnapshotSerengeti_S1-11_v2_1.json.zip"
URLS=(
  "https://storage.googleapis.com/public-datasets-lila/snapshotserengeti-v-2-0/$ZIP_NAME"
  "https://lilawildlife.blob.core.windows.net/lila-wildlife/snapshotserengeti-v-2-0/$ZIP_NAME"
)
ZIP_SIZE=188504736
ZIP_MD5="bbf087be2ebfe83916a741ed33b53aa6"
ZIP_SHA256="08cdc48f487fdf9c836a1400e38aa5a2c8a86c37643deb802b2de6f05dd68d61"
MAX_ATTEMPTS=12

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# 1. license evidence (small page, re-checked every run)
rm -f "$DOWNLOAD_DIR/lila_snapshot_serengeti.html.part"
curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --retry-all-errors \
  --connect-timeout 60 --max-time 300 --max-filesize 5000000 --user-agent "$UA" \
  --output "$DOWNLOAD_DIR/lila_snapshot_serengeti.html.part" "$PAGE_URL" < /dev/null
mv "$DOWNLOAD_DIR/lila_snapshot_serengeti.html.part" "$DOWNLOAD_DIR/lila_snapshot_serengeti.html"
"${PY[@]}" check-license "$DOWNLOAD_DIR/lila_snapshot_serengeti.html"

# 2. combined S1-11 v2.1 metadata JSON zip
check_zip_bytes() {  # check_zip_bytes <file>
  local size md5 sha
  size="$(stat -c %s "$1")"
  if [ "$size" -ne "$ZIP_SIZE" ]; then echo "size mismatch: $size != $ZIP_SIZE" >&2; return 1; fi
  md5="$(md5sum "$1" | cut -d' ' -f1)"
  if [ "$md5" != "$ZIP_MD5" ]; then echo "md5 mismatch: $md5 != $ZIP_MD5" >&2; return 1; fi
  sha="$(sha256sum "$1" | cut -d' ' -f1)"
  if [ "$sha" != "$ZIP_SHA256" ]; then echo "sha256 mismatch: $sha != $ZIP_SHA256" >&2; return 1; fi
}

OUT="$DOWNLOAD_DIR/$ZIP_NAME"
if [ -f "$OUT" ] && check_zip_bytes "$OUT"; then
  echo "already present and valid: $OUT"
else
  rm -f "$OUT"
  attempt=0
  while :; do
    have=0
    [ -f "$OUT.part" ] && have="$(stat -c %s "$OUT.part")"
    if [ "$have" -eq "$ZIP_SIZE" ]; then break; fi
    if [ "$have" -gt "$ZIP_SIZE" ]; then echo "oversized partial; restarting"; rm -f "$OUT.part"; continue; fi
    attempt=$((attempt + 1))
    if [ "$attempt" -gt "$MAX_ATTEMPTS" ]; then
      echo "FATAL: $ZIP_NAME incomplete after $MAX_ATTEMPTS attempts ($have of $ZIP_SIZE bytes)" >&2
      exit 1
    fi
    url="${URLS[$(( (attempt - 1) / 3 % ${#URLS[@]} ))]}"  # 3 tries per host, then switch
    echo "[$(date -Is)] attempt $attempt from $url (have $have bytes)"
    if ! curl --fail --silent --show-error --location -C - --retry 10 --retry-delay 5 \
        --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
        --max-filesize $((ZIP_SIZE + 4096)) --user-agent "$UA" \
        --output "$OUT.part" "$url" < /dev/null; then
      echo "curl interrupted at attempt $attempt; resuming"
      sleep $((attempt < 6 ? 5 * attempt : 30))
    fi
  done
  if ! check_zip_bytes "$OUT.part"; then
    rm -f "$OUT.part"
    echo "FATAL: $ZIP_NAME failed the pinned size/MD5 check" >&2
    exit 1
  fi
  mv "$OUT.part" "$OUT"
fi
sha256sum "$OUT" | tee "$DOWNLOAD_DIR/$ZIP_NAME.sha256"
"${PY[@]}" check-zip "$OUT"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
