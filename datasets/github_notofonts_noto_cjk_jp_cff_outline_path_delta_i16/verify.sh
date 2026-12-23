#!/usr/bin/env bash
# Re-decode every pinned font and check samples, index, ingest stats and
# manifest totals against the stored int16 values.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="github_notofonts_noto_cjk_jp_cff_outline_path_delta_i16"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"
python3 -I "$RECIPE_DIR/scripts/cff_paths.py" selftest
python3 -I "$RECIPE_DIR/scripts/cff_paths.py" check-downloads \
  --fonts-tsv "$RECIPE_DIR/scripts/fonts.tsv" \
  --download-dir "$DATA_DIR/downloads/$DATASET_ID"
python3 -I "$RECIPE_DIR/scripts/cff_paths.py" verify \
  --fonts-tsv "$RECIPE_DIR/scripts/fonts.tsv" \
  --download-dir "$DATA_DIR/downloads/$DATASET_ID" \
  --index "$DATA_DIR/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_DIR/filtered/$DATASET_ID/ingest_stats.json" \
  --data-root "$DATA_DIR" \
  --manifest "$RECIPE_DIR/manifest.toml"
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
