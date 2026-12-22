#!/usr/bin/env bash
# Build: from the local pinned MusicNet label CSVs only, emit the start_time
# column of each recording's label file (stored row order) as little-endian
# uint32, one sample per recording, plus the sample index.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_musicnet_note_onset_sample_index_u32"
SERIES_ID="note_onset_sample_index_u32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/musicnet_labels.py" selftest
if [ ! -s "$DATA_ROOT/downloads/$DATASET_ID/label_sha256.tsv" ]; then
  echo "FATAL: downloads not validated; run download.sh first" >&2
  exit 1
fi
python3 -I "$RECIPE_DIR/scripts/musicnet_labels.py" build "$DATA_ROOT" "$RECIPE_DIR/sources.tsv" "$DATASET_ID" "$SERIES_ID"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
