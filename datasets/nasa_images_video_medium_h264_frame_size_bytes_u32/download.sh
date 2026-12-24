#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DD="$DATA_DIR" ;; *) DD="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_images_video_medium_h264_frame_size_bytes_u32"
export PYTHONDONTWRITEBYTECODE=1
LOG_DIR="$DD/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# Byte-range GETs only (curl): per pinned ~medium.mp4, the top-level box
# headers, the complete moov box and at most 4096 bytes of the mdat payload.
# The mdat payload itself is never fetched. ETag and Content-Length are
# checked on every response against sources.tsv (drift is fatal).
command -v curl >/dev/null || { echo "curl is required" >&2; exit 1; }
DOWNLOAD_DIR="$DD/downloads/$DATASET_ID"
mkdir -p "$DOWNLOAD_DIR/items"
python3 "$RECIPE_DIR/scripts/fetch_ranges.py" "$RECIPE_DIR/sources.tsv" "$DOWNLOAD_DIR/items" --jobs 6

n_json=$(find "$DOWNLOAD_DIR/items" -maxdepth 1 -name '*.json' | wc -l)
n_skip=$(($(wc -l < "$DOWNLOAD_DIR/skipped.tsv") - 1))
n_rows=$(($(wc -l < "$RECIPE_DIR/sources.tsv") - 1))
echo "items_complete=$n_json skipped=$n_skip pinned=$n_rows"
echo "skipped by reason:"
tail -n +2 "$DOWNLOAD_DIR/skipped.tsv" | cut -f3 | sort | uniq -c
[[ $((n_json + n_skip)) -eq $n_rows ]] || { echo "incomplete download" >&2; exit 1; }
echo "bytes_on_disk=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
