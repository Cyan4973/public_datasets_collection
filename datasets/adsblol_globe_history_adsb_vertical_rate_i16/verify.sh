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
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

AB_FILE="$DL/$TAG.tar.ab"
printf '%s  %s\n' "29a68e0dbe4aa6ff6ff5c6d781124248569a477670f607df01e1fc3f09f1b6fa" "$AB_FILE" \
  | sha256sum --check --status || { echo "FATAL: part .ab SHA-256 mismatch" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/verify_traces.py" \
  --inputs "$DL/$TAG.tar.aa.range_762891776-1999999999" "$AB_FILE" \
  --index "$REPO_ROOT/$DATA_DIR/index/$DATASET_ID/samples.jsonl" \
  --manifest "$RECIPE_DIR/manifest.toml" \
  --data-root "$REPO_ROOT/$DATA_DIR" \
  --summary "$REPO_ROOT/$DATA_DIR/filtered/$DATASET_ID/verify_summary.json"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
