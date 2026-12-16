#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="adsblol_globe_history_adsb_vertical_rate_i16"
TAG="v2025.12.30-planes-readsb-prod-0"
DL="$REPO_ROOT/$DATA_DIR/downloads/$DATASET_ID"
LOG_DIR="$REPO_ROOT/$DATA_DIR/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

RANGE_FILE="$DL/$TAG.tar.aa.range_762891776-1999999999"
AB_FILE="$DL/$TAG.tar.ab"
for f in "$RANGE_FILE" "$AB_FILE"; do
  [ -s "$f" ] || { echo "FATAL: missing $f; run download.sh first" >&2; exit 1; }
done

python3 -I "$RECIPE_DIR/scripts/adsb_traces.py" \
  --inputs "$RANGE_FILE" "$AB_FILE" \
  --samples-dir "$REPO_ROOT/$DATA_DIR/samples/$DATASET_ID" \
  --index "$REPO_ROOT/$DATA_DIR/index/$DATASET_ID/samples.jsonl" \
  --stats "$REPO_ROOT/$DATA_DIR/filtered/$DATASET_ID/ingest_stats.json" \
  --data-root "$REPO_ROOT/$DATA_DIR"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
