#!/usr/bin/env bash
# Independently re-derive every sample from the local tar.aa prefix with the
# standard tarfile module and check index, skipped list and manifest totals.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="adsblol_globe_history_2026_adsb_baro_altitude_ft_i32"
TAG="v2026.12.21-planes-readsb-prod-0"
DL="$REPO_ROOT/$DATA_DIR/downloads/$DATASET_ID"
LOG_DIR="$REPO_ROOT/$DATA_DIR/logs/$DATASET_ID"
FILTERED="$REPO_ROOT/$DATA_DIR/filtered/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

PREFIX_FILE="$DL/$TAG.tar.aa.range_0-1249999999"
[ "$(stat -c %s "$PREFIX_FILE")" = "1250000000" ] || { echo "FATAL: prefix size wrong" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/verify_altitude.py" \
  --input "$PREFIX_FILE" \
  --index "$REPO_ROOT/$DATA_DIR/index/$DATASET_ID/samples.jsonl" \
  --skipped "$FILTERED/skipped_traces.jsonl" \
  --manifest "$RECIPE_DIR/manifest.toml" \
  --data-root "$REPO_ROOT/$DATA_DIR" \
  --summary "$FILTERED/verify_summary.json"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
