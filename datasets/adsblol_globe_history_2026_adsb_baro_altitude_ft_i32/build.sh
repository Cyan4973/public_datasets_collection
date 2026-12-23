#!/usr/bin/env bash
# Build int32 barometric-altitude samples (one per aircraft-day trace) from the
# local tar.aa prefix. Local files only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="adsblol_globe_history_2026_adsb_baro_altitude_ft_i32"
TAG="v2026.12.21-planes-readsb-prod-0"
RANGE_BYTES=1250000000
DL="$REPO_ROOT/$DATA_DIR/downloads/$DATASET_ID"
LOG_DIR="$REPO_ROOT/$DATA_DIR/logs/$DATASET_ID"
FILTERED="$REPO_ROOT/$DATA_DIR/filtered/$DATASET_ID"
mkdir -p "$LOG_DIR" "$FILTERED"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

PREFIX_FILE="$DL/$TAG.tar.aa.range_0-1249999999"
[ -s "$PREFIX_FILE" ] || { echo "FATAL: missing $PREFIX_FILE; run download.sh first" >&2; exit 1; }
[ "$(stat -c %s "$PREFIX_FILE")" = "$RANGE_BYTES" ] || { echo "FATAL: $PREFIX_FILE is not $RANGE_BYTES bytes" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/altitude_traces.py" \
  --input "$PREFIX_FILE" \
  --samples-dir "$REPO_ROOT/$DATA_DIR/samples/$DATASET_ID" \
  --index "$REPO_ROOT/$DATA_DIR/index/$DATASET_ID/samples.jsonl" \
  --stats "$FILTERED/ingest_stats.json" \
  --skipped "$FILTERED/skipped_traces.jsonl" \
  --data-root "$REPO_ROOT/$DATA_DIR"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
