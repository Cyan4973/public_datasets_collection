#!/usr/bin/env bash
# Independent re-derivation and byte comparison of every sample.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="openipf_powerlifting_attempt_kg_f16"
LOG_DIR="$REPO_ROOT/$DATA_DIR/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

DL="$REPO_ROOT/$DATA_DIR/downloads/$DATASET_ID"
python3 -I "$RECIPE_DIR/scripts/openipf_verify.py" \
  --zip "$DL/openipf-latest.zip" \
  --snapshot-json "$DL/snapshot.json" \
  --manifest "$RECIPE_DIR/manifest.toml" \
  --index "$REPO_ROOT/$DATA_DIR/index/$DATASET_ID/samples.jsonl" \
  --data-root "$REPO_ROOT/$DATA_DIR"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
