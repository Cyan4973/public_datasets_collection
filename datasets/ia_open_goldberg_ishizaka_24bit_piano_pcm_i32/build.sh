#!/usr/bin/env bash
# Decode the 10 pinned Open Goldberg Variations FLAC tracks (local files only):
# ffmpeg -> packed signed 24-bit LE stereo, MD5 of the full decoded stream must
# equal the FLAC STREAMINFO MD5 (bit-exact), then the left channel is written as
# sign-extended little-endian int32, one sample per complete track.
# Required decoder: ffmpeg (FLAC support).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ia_open_goldberg_ishizaka_24bit_piano_pcm_i32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR" "$DATA_ROOT/samples/$DATASET_ID" "$DATA_ROOT/index/$DATASET_ID" "$DATA_ROOT/filtered/$DATASET_ID"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

command -v ffmpeg >/dev/null 2>&1 || { echo "FATAL: ffmpeg is required to decode FLAC" >&2; exit 1; }
echo "decoder: $(ffmpeg -version | head -n 1)"
python3 -I "$RECIPE_DIR/scripts/goldberg.py" selftest
python3 -I "$RECIPE_DIR/scripts/goldberg.py" build --data-root "$DATA_ROOT"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
