#!/usr/bin/env bash
# Fetch the 96 pinned CC0 iNaturalist original.jpg objects listed in sources.tsv
# from the public AWS Open Data bucket, validate size + MD5 (S3 ETag), then
# validate the pinned encoder regime and a complete entropy decode of each file.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ABS="$DATA_DIR" ;; *) DATA_ABS="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="inat_open_data_cc0_photo_jpeg_luma_dct_coefficients_i16"
DOWNLOAD_DIR="$DATA_ABS/downloads/$DATASET_ID"
PHOTO_DIR="$DOWNLOAD_DIR/photos"
LOG_DIR="$DATA_ABS/logs/$DATASET_ID"
UA="openzl-public-datasets-inat-download/1.0"

mkdir -p "$PHOTO_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

count=0
total=0
while IFS=$'\t' read -r photo_id observation_id created_on login taxon iconic width height size_bytes md5 dri url; do
  [[ "$photo_id" != "photo_id" ]] || continue
  [[ "$url" == "https://inaturalist-open-data.s3.amazonaws.com/photos/$photo_id/original.jpg" ]] || {
    echo "unexpected url for photo $photo_id: $url" >&2; exit 1; }
  target="$PHOTO_DIR/$photo_id.jpg"
  if [[ -f "$target" && "$(stat -c %s "$target")" == "$size_bytes" ]] \
     && [[ "$(md5sum "$target" | awk '{print $1}')" == "$md5" ]]; then
    echo "cache_hit photo=$photo_id bytes=$size_bytes"
  else
    rm -f "$target"
    echo "fetch photo=$photo_id bytes=$size_bytes"
    curl --globoff --fail --silent --show-error --location -C - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --max-filesize 20000000 \
      --user-agent "$UA" --output "$target.part" "$url"
    actual="$(stat -c %s "$target.part")"
    if [[ "$actual" != "$size_bytes" ]]; then
      echo "size mismatch photo=$photo_id expected=$size_bytes actual=$actual" >&2
      rm -f "$target.part"; exit 1
    fi
    got_md5="$(md5sum "$target.part" | awk '{print $1}')"
    if [[ "$got_md5" != "$md5" ]]; then
      echo "MD5 mismatch photo=$photo_id expected=$md5 actual=$got_md5" >&2
      rm -f "$target.part"; exit 1
    fi
    head -c 3 "$target.part" | od -An -tx1 | grep -q "ff d8 ff" || {
      echo "not a JPEG: photo=$photo_id" >&2; rm -f "$target.part"; exit 1; }
    mv "$target.part" "$target"
  fi
  count=$((count + 1))
  total=$((total + size_bytes))
done < "$RECIPE_DIR/sources.tsv"

[[ "$count" == 96 ]] || { echo "unexpected photo count $count" >&2; exit 1; }
echo "fetched photos=$count bytes=$total"

# Semantic validation: pinned SOF0/4:2:0/q95-DQT regime and full entropy decode.
python3 -I "$RECIPE_DIR/scripts/inat_jpeg.py" check \
  --repo-root "$REPO_ROOT" --data-dir "$DATA_DIR" --sources "$RECIPE_DIR/sources.tsv"

echo "[$(date -Is)] download done dataset=$DATASET_ID photos=$count bytes=$total"
