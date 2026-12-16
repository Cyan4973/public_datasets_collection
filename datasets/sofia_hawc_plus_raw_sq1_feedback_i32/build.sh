#!/usr/bin/env bash
# Decode Timestream.SQ1Feedback (5248J, big-endian) of every pinned HAWC+ RAW file into
# one frame-major little-endian int32 sample per file. Local files only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="sofia_hawc_plus_raw_sq1_feedback_i32"
FILES_TSV="${FILES_TSV:-$RECIPE_DIR/files.tsv}"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/hawc_raw.py" selftest
rm -rf "$DATA_ROOT/samples/$DATASET_ID" "$DATA_ROOT/index/$DATASET_ID"
python3 -I "$RECIPE_DIR/scripts/hawc_raw.py" build --data-root "$DATA_ROOT" --files "$FILES_TSV"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
