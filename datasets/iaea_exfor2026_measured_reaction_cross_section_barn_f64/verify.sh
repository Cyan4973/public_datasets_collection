#!/usr/bin/env bash
# Independently re-derive the selection and values from the local zip and
# check samples, index and manifest totals.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ABS="$DATA_DIR" ;; *) DATA_ABS="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="iaea_exfor2026_measured_reaction_cross_section_barn_f64"
LOG_DIR="$DATA_ABS/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/verify_exfor_sig.py" \
  --archive "$DATA_ABS/downloads/$DATASET_ID/exfor-2026.zip" \
  --index "$DATA_ABS/index/$DATASET_ID/samples.jsonl" \
  --data-root "$DATA_ABS" \
  --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
