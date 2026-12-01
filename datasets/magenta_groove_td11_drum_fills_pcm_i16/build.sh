#!/usr/bin/env bash
# Build one raw little-endian int16 interleaved-stereo sample per Groove fill
# WAV (its complete RIFF data chunk, unchanged) plus the sample index.
# Local files only: requires a completed download.sh.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="magenta_groove_td11_drum_fills_pcm_i16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

# Structural re-check of the downloaded members (size, CRC-32, RIFF fmt).
python3 -I "$RECIPE_DIR/scripts/groove_zip.py" final-check \
  --selection "$RECIPE_DIR/selection.tsv" --wav-dir "$DOWNLOAD_DIR/wav"
python3 -I "$RECIPE_DIR/scripts/groove_zip.py" evidence \
  --evidence-dir "$DOWNLOAD_DIR/evidence" --selection "$RECIPE_DIR/selection.tsv"

python3 -I "$RECIPE_DIR/scripts/build_samples.py" \
  --selection "$RECIPE_DIR/selection.tsv" \
  --wav-dir "$DOWNLOAD_DIR/wav" \
  --info-csv "$DOWNLOAD_DIR/evidence/info.csv" \
  --data-root "$DATA_ROOT" \
  --stats-out "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
