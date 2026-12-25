#!/usr/bin/env bash
# Download the AWS Open Data registry entry (licence evidence) and the 72
# pinned AOT sky-camera frames listed in selection.tsv (one middle frame from
# each of 72 evenly spaced flight sequences of part1-3). Every PNG is checked
# against its pinned size and S3 ETag (single-part MD5) and must carry the
# IHDR 2448x2048 / bit depth 8 / colour type 0 / non-interlaced.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="aws_airborne_object_tracking_sky_camera_frames_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
AOT="$RECIPE_DIR/scripts/aot.py"
SELECTION="$RECIPE_DIR/selection.tsv"
BUCKET="https://airborne-obj-detection-challenge-training.s3.amazonaws.com"
REGISTRY_URL="https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/airborne-object-tracking.yaml"
UA="openzl-public-datasets/1.0"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$DOWNLOAD_DIR/registry" "$DOWNLOAD_DIR/frames" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

size_of() { stat -L -c %s "$1"; }

# 1. Licence evidence: AWS Open Data registry YAML (CDLA-Permissive-1.0).
yaml="$DOWNLOAD_DIR/registry/airborne-object-tracking.yaml"
rm -f "$yaml.part"
curl --fail --silent --show-error --location \
  --retry 5 --retry-delay 5 --retry-all-errors \
  --max-time 120 --max-filesize 1000000 \
  --user-agent "$UA" --output "$yaml.part" "$REGISTRY_URL"
mv "$yaml.part" "$yaml"
python3 -I "$AOT" check-license "$yaml"

# 2. The pinned selection must be structurally valid before any frame fetch.
python3 -I "$AOT" check-selection "$SELECTION"

# 3. Frames (about 179 MB in 72 files of 1.7-3.0 MB), resumable per file.
fetched=0; cached=0
while IFS=$'\t' read -r ordinal gi part seq nframes mid key size etag; do
  [ "$ordinal" = "ordinal" ] && continue
  fname="${key##*/}"
  mkdir -p "$DOWNLOAD_DIR/frames/$part"
  dest="$DOWNLOAD_DIR/frames/$part/$fname"
  if [ -f "$dest" ] && [ "$(size_of "$dest")" = "$size" ] \
     && python3 -I "$AOT" check-png "$dest" "$size" "$etag" > /dev/null; then
    cached=$((cached + 1))
    continue
  fi
  rm -f "$dest"
  part_file="$dest.part"
  if [ -f "$part_file" ] && [ "$(size_of "$part_file")" -gt "$size" ]; then
    rm -f "$part_file"
  fi
  curl --fail --location --show-error --silent \
    -C - --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 \
    --max-filesize $((size + 1)) \
    --user-agent "$UA" --output "$part_file" "$BUCKET/$key"
  if [ "$(size_of "$part_file")" != "$size" ]; then
    echo "FATAL: $key is $(size_of "$part_file") bytes, expected $size; re-run to resume" >&2
    exit 1
  fi
  if ! python3 -I "$AOT" check-png "$part_file" "$size" "$etag"; then
    echo "FATAL: $key failed the size/MD5/IHDR check; removed" >&2
    rm -f "$part_file"
    exit 1
  fi
  mv "$part_file" "$dest"
  fetched=$((fetched + 1))
  echo "frame $ordinal $part/$fname size=$size ok"
done < "$SELECTION"

n=$(find "$DOWNLOAD_DIR/frames" -name '*.png' -type f | wc -l)
if [ "$n" != 72 ]; then
  echo "FATAL: expected 72 frames on disk, found $n" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID fetched=$fetched cached=$cached frames=$n bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
