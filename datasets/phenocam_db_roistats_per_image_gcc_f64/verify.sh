#!/usr/bin/env bash
# Independently re-parse every downloaded roistats.csv (plain split parser,
# integer lattice check), compare emitted samples byte-for-byte, re-derive
# index rows, recompute min/max from the stored float64 words, reject
# constant / degenerate / duplicate samples, check manifest sample_count and
# total_size_bytes, and compare per-ROI value counts and sha256 against
# pinned_output.tsv (set PHENOCAM_ALLOW_DRIFT=1 to accept upstream
# reprocessing of a re-downloaded live file; drift is always reported).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="phenocam_db_roistats_per_image_gcc_f64"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"
python3 -I "$RECIPE_DIR/scripts/phenocam_gcc.py" verify \
  --selection "$RECIPE_DIR/selection.tsv" \
  --downloads "$DATA_ROOT/downloads/$DATASET_ID" \
  --samples-dir "$DATA_ROOT/samples/$DATASET_ID" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --data-root "$DATA_ROOT" \
  --manifest "$RECIPE_DIR/manifest.toml" \
  --pinned "$RECIPE_DIR/pinned_output.tsv"
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
