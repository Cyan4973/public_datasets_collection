#!/usr/bin/env bash
# Independently re-derive every sample from the local prefixes and check the
# index, the manifest counts, and degeneracy rules.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ABS="$DATA_DIR" ;; *) DATA_ABS="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="rodare_gelbe_cebr3_pmt_waveform_u16"
LOG_DIR="$DATA_ABS/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/verify_rodare.py" \
  --manifest "$RECIPE_DIR/manifest.toml" \
  --runs "$RECIPE_DIR/runs.tsv" \
  --downloads "$DATA_ABS/downloads/$DATASET_ID" \
  --index "$DATA_ABS/index/$DATASET_ID/samples.jsonl" \
  --data-root "$DATA_ABS"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
