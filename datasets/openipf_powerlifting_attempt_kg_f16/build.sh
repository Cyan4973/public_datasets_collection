#!/usr/bin/env bash
# Local-only build: pinned OpenIPF zip -> exact little-endian IEEE binary16
# attempt-load samples, one federation per sample per lift.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="openipf_powerlifting_attempt_kg_f16"
LOG_DIR="$REPO_ROOT/$DATA_DIR/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

DL="$REPO_ROOT/$DATA_DIR/downloads/$DATASET_ID"
for f in "$DL/openipf-latest.zip" "$DL/snapshot.json"; do
  [ -s "$f" ] || { echo "FATAL: missing $f; run download.sh first" >&2; exit 1; }
done

python3 -I "$RECIPE_DIR/scripts/openipf_build.py" \
  --zip "$DL/openipf-latest.zip" \
  --snapshot-json "$DL/snapshot.json" \
  --samples-dir "$REPO_ROOT/$DATA_DIR/samples/$DATASET_ID" \
  --index "$REPO_ROOT/$DATA_DIR/index/$DATASET_ID/samples.jsonl" \
  --stats "$REPO_ROOT/$DATA_DIR/filtered/$DATASET_ID/ingest_stats.json" \
  --data-root "$REPO_ROOT/$DATA_DIR"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
