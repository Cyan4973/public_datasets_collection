#!/usr/bin/env bash
# Independently re-derive the selection (including the >= 80% dominance skip
# rule) from the cached central directories and member spans, re-inflate
# every member with a one-shot decoder, byte-compare each sample, recompute
# the index statistics, reject constant frames and duplicates, and check the
# index against manifest.toml.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="tartanair_v1_seg_left_airsim_semantic_label_ids_u8"
LOG_DIR="$REPO_ROOT/$DATA_DIR/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/tartanair_seg.py" verify \
  --repo-root "$REPO_ROOT" --data-dir "$DATA_DIR" --sources "$RECIPE_DIR/sources.tsv" \
  --manifest "$RECIPE_DIR/manifest.toml"
if [[ -f "$RECIPE_DIR/selection.lock.tsv" ]]; then
  cmp "$RECIPE_DIR/selection.lock.tsv" "$REPO_ROOT/$DATA_DIR/downloads/$DATASET_ID/selection.tsv"
  echo "selection matches selection.lock.tsv"
fi

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
