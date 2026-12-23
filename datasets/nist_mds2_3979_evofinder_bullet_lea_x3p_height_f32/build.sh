#!/usr/bin/env bash
# Build one raw little-endian float32 sample per pinned Evofinder land-1 X3P
# (bindata/data.bin verbatim, canonical NaN kept) plus the sample index.
# Uses only files already under $DATA_DIR/downloads/<id>/x3p/.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nist_mds2_3979_evofinder_bullet_lea_x3p_height_f32"
X3P_DIR="$DATA_ROOT/downloads/$DATASET_ID/x3p"
SAMPLES_DIR="$DATA_ROOT/samples/$DATASET_ID"
INDEX_DIR="$DATA_ROOT/index/$DATASET_ID"
FILTERED_DIR="$DATA_ROOT/filtered/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR" "$SAMPLES_DIR" "$INDEX_DIR" "$FILTERED_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

if [ ! -d "$X3P_DIR" ]; then
  echo "FATAL: $X3P_DIR missing; run download.sh first" >&2
  exit 1
fi
python3 "$RECIPE_DIR/scripts/evo_tool.py" final-check --selection "$RECIPE_DIR/selection.tsv" --x3p-dir "$X3P_DIR"
python3 "$RECIPE_DIR/scripts/build_samples.py" \
  --selection "$RECIPE_DIR/selection.tsv" --x3p-dir "$X3P_DIR" \
  --data-root "$DATA_ROOT" --samples-dir "$SAMPLES_DIR" \
  --index "$INDEX_DIR/samples.jsonl" --stats-out "$FILTERED_DIR/ingest_stats.json"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
