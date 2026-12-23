#!/usr/bin/env bash
# Download Mendeley Data 8633hm46p5 version 1 (Woodling et al., DAM5H
# Drosophila activity monitor files, CC BY 4.0): the dataset metadata record
# (licence evidence) and the whole 36,008,716-byte bulk zip. The per-file
# public-files endpoint answers a Cloudflare 403 to curl, so only the
# public-api bulk zip endpoint is used. It answers 302 to a presigned S3 URL
# valid for 300 s; every (resumed) attempt re-resolves the redirect.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mendeley_woodling_dam5h_drosophila_beam_crossing_counts_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
export PYTHONDONTWRITEBYTECODE=1

ZIP_URL="https://data.mendeley.com/public-api/zip/8633hm46p5/download/1"
META_URL="https://data.mendeley.com/public-api/datasets/8633hm46p5?version=1"
ZIP_SIZE=36008716
MAX_TRIES="${MAX_TRIES:-10}"
UA="openzl-public-datasets-dam5h/1.0"
CHECK="$RECIPE_DIR/scripts/dam_download_check.py"
ZIP="$DOWNLOAD_DIR/8633hm46p5-1.zip"

echo "[$(date -Is)] download start dataset=$DATASET_ID"
size_of() { stat -L -c %s "$1"; }

# 1. Dataset metadata (identity, DOI, licence). Small; refetched every run.
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
  --max-time 120 --max-filesize 5000000 --user-agent "$UA" \
  --output "$DOWNLOAD_DIR/dataset_v1.json.part" "$META_URL"
mv "$DOWNLOAD_DIR/dataset_v1.json.part" "$DOWNLOAD_DIR/dataset_v1.json"
python3 -I -B "$CHECK" meta "$DOWNLOAD_DIR/dataset_v1.json"

# 2. Bulk zip, resumable into a .part file, validated before the rename.
if [ -f "$ZIP" ] && python3 -I -B "$CHECK" zip "$ZIP" >/dev/null 2>&1; then
  echo "cache_hit file=$(basename "$ZIP")"
else
  part="$ZIP.part"
  [ -f "$ZIP" ] && mv "$ZIP" "$part"
  touch "$part"
  if [ "$(size_of "$part")" -gt "$ZIP_SIZE" ]; then
    echo "discarding oversized partial"; : > "$part"
  fi
  try=1
  while [ "$(size_of "$part")" -lt "$ZIP_SIZE" ]; do
    have="$(size_of "$part")"
    [ "$have" -gt 0 ] && echo "resuming at byte $have (attempt $try)"
    # --location re-resolves the 302 to a fresh presigned URL on every attempt.
    if ! curl --fail --silent --show-error --location --globoff \
        --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
        --continue-at - --user-agent "$UA" --output "$part" "$ZIP_URL"; then
      echo "  attempt $try failed at bytes=$(size_of "$part")"
    fi
    if [ "$(size_of "$part")" -ge "$ZIP_SIZE" ]; then break; fi
    if [ "$try" -ge "$MAX_TRIES" ]; then
      echo "FATAL: giving up after $try attempts (re-run to resume)" >&2
      exit 1
    fi
    try=$((try + 1))
    sleep $((try * 5))
  done
  if ! python3 -I -B "$CHECK" zip "$part"; then
    echo "FATAL: zip failed validation (size must be exactly $ZIP_SIZE); removing it" >&2
    rm -f "$part"
    exit 1
  fi
  mv "$part" "$ZIP"
fi
python3 -I -B "$CHECK" zip "$ZIP"

echo "[$(date -Is)] download done dataset=$DATASET_ID zip_bytes=$(size_of "$ZIP")"
