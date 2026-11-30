#!/usr/bin/env bash
# Re-derive every frame from the pinned TIFFs and byte-compare with the
# emitted samples; audit the index, manifest totals and degeneracy bounds.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="hf_pivtools_turbulent_channel_synthetic_particle_images_u8"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$REPO_ROOT/$DATA_DIR" ;; esac
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"
python3 -I "$RECIPE_DIR/scripts/piv_frames.py" verify \
  --pins "$RECIPE_DIR/pins.tsv" \
  --downloads "$DATA_DIR/downloads/$DATASET_ID" \
  --index "$DATA_DIR/index/$DATASET_ID/samples.jsonl" \
  --manifest "$RECIPE_DIR/manifest.toml" \
  --data-root "$DATA_DIR"
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
