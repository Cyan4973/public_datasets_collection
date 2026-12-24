#!/usr/bin/env bash
# Parse the downloaded roistats.csv files (local files only), keep rows dated
# on or before the pinned cutoff, drop NA / empty / off-lattice gcc tokens,
# and emit one raw little-endian float64 gcc sample per ROI file plus the
# sample index and ingest summary.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="phenocam_db_roistats_per_image_gcc_f64"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TOOL="$RECIPE_DIR/scripts/phenocam_gcc.py"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"
python3 -I "$TOOL" selftest
python3 -I "$TOOL" check-license --page "$DATA_ROOT/downloads/$DATASET_ID/fairuse_statement.html"
python3 -I "$TOOL" check-api --api "$DATA_ROOT/downloads/$DATASET_ID/roilists.json" --selection "$RECIPE_DIR/selection.tsv"
python3 -I "$TOOL" build \
  --selection "$RECIPE_DIR/selection.tsv" \
  --downloads "$DATA_ROOT/downloads/$DATASET_ID" \
  --samples-dir "$DATA_ROOT/samples/$DATASET_ID" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --data-root "$DATA_ROOT"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
