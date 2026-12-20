#!/usr/bin/env bash
# Independently re-derive and digest-compare every IDEAL mains power sample.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="edinburgh_ideal_household_mains_apparent_power_1hz_u16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/ideal_zip.py" check \
  --selection "$DATA_ROOT/downloads/$DATASET_ID/selection.tsv" --pinned "$RECIPE_DIR/members.tsv"
python3 -I "$RECIPE_DIR/scripts/ideal_verify.py" --data-root "$DATA_ROOT" \
  --pinned "$RECIPE_DIR/members.tsv" --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
