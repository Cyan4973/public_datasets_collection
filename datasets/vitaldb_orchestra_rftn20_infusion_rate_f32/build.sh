#!/usr/bin/env bash
# Decode the locally stored Orchestra/RFTN20_RATE tracks into one float32
# sample per surgical case. Uses only files under $DATA_DIR/downloads/<id>/.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="vitaldb_orchestra_rftn20_infusion_rate_f32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/vitaldb_rftn20.py" selftest
python3 -I "$RECIPE_DIR/scripts/vitaldb_rftn20.py" build \
  --sources "$RECIPE_DIR/sources.tsv" \
  --track-dir "$DATA_ROOT/downloads/$DATASET_ID/tracks" \
  --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
