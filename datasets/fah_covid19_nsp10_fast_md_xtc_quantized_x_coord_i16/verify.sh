#!/usr/bin/env bash
# Re-decode every local trajectory and byte-compare it with the emitted samples;
# check index/manifest consistency, physical plausibility and non-degeneracy.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="fah_covid19_nsp10_fast_md_xtc_quantized_x_coord_i16"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/xtc_selftest.py"

python3 -I "$RECIPE_DIR/scripts/fah_xtc.py" verify \
  --sources "$RECIPE_DIR/sources.tsv" \
  --downloads "$DATA_DIR/downloads/$DATASET_ID" \
  --data-root "$DATA_DIR" \
  --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
