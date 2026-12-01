#!/usr/bin/env bash
# Re-derive every sample from the pinned PNGs with an independent decoder,
# byte-compare, recompute index fields and statistics, reject degenerate or
# duplicate images, and check the manifest totals and the aggregate pin.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="hf_fppmlbench_virtus_fringe_projection_images_u8"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$REPO_ROOT/$DATA_DIR" ;; esac
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
SCRIPTS="$RECIPE_DIR/scripts"
export PYTHONDONTWRITEBYTECODE=1
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"
AGG="$(python3 -I -c 'import sys; sys.path.insert(0, sys.argv[1]); import fpp_frames; print(fpp_frames.AGGREGATE_SHA256)' "$SCRIPTS")"
python3 -I "$SCRIPTS/fpp_verify.py" \
  --pins "$RECIPE_DIR/pins.tsv" \
  --downloads "$DATA_DIR/downloads/$DATASET_ID" \
  --index "$DATA_DIR/index/$DATASET_ID/samples.jsonl" \
  --manifest "$RECIPE_DIR/manifest.toml" \
  --data-root "$DATA_DIR" \
  --aggregate "$AGG"
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
