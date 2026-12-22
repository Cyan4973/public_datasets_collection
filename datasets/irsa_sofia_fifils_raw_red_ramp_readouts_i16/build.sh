#!/usr/bin/env bash
# Decode the 16 x 25 science pixels of FIFILS_rawdata.DATA (468I, big-endian int16) of every
# pinned FIFI-LS red raw file into one pixel-major little-endian int16 sample per file.
# Local files only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="irsa_sofia_fifils_raw_red_ramp_readouts_i16"
FILES_TSV="${FILES_TSV:-$RECIPE_DIR/files.tsv}"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/fifils_raw.py" selftest
rm -rf "$DATA_ROOT/samples/$DATASET_ID" "$DATA_ROOT/index/$DATASET_ID"
python3 -I "$RECIPE_DIR/scripts/fifils_raw.py" build --data-root "$DATA_ROOT" --files "$FILES_TSV"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
