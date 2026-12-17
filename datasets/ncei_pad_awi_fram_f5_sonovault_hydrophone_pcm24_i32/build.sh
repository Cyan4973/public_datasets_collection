#!/usr/bin/env bash
# Decode the 8 pinned FRAM F5-17 SV1088 FLAC recordings (local files only):
# ffmpeg -> packed signed 24-bit LE mono, MD5 of the full decoded stream must
# equal the FLAC STREAMINFO MD5 (bit-exact), then each complete 10-minute file is
# written as sign-extended little-endian int32 (one sample per file).
# Required decoder: ffmpeg (FLAC support).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ncei_pad_awi_fram_f5_sonovault_hydrophone_pcm24_i32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR" "$DATA_ROOT/samples/$DATASET_ID" "$DATA_ROOT/index/$DATASET_ID" "$DATA_ROOT/filtered/$DATASET_ID"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

command -v ffmpeg >/dev/null 2>&1 || { echo "FATAL: ffmpeg is required to decode FLAC" >&2; exit 1; }
echo "decoder: $(ffmpeg -version | head -n 1)"
python3 -I "$RECIPE_DIR/scripts/fram.py" selftest
python3 -I "$RECIPE_DIR/scripts/fram.py" build --data-root "$DATA_ROOT"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
