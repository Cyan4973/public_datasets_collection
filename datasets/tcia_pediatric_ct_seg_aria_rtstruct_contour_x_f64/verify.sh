#!/usr/bin/env bash
# Independently re-derive every sample (raw tag scan, not the build's sequence
# walker) and check structure, non-degeneracy, index, stats, floors, manifest.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="tcia_pediatric_ct_seg_aria_rtstruct_contour_x_f64"
LOG_DIR="$REPO_ROOT/$DATA_DIR/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

python3 "$RECIPE_DIR/scripts/verify_samples.py" \
  --pins "$RECIPE_DIR/pinned_series.tsv" \
  --zip-dir "$REPO_ROOT/$DATA_DIR/downloads/$DATASET_ID/zips" \
  --data-root "$REPO_ROOT/$DATA_DIR" \
  --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
