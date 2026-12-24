#!/usr/bin/env bash
# Build one raw uint8 2048x2048 green-plane sample per FIVES test-split fundus
# photograph from the local pinned parquet (no network access).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_tyluan_fives_topcon_fundus_green_channel_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PARQUET="$DATA_ROOT/downloads/$DATASET_ID/test-00000-of-00001.parquet"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

if [ ! -s "$PARQUET" ]; then
  echo "FATAL: missing $PARQUET; run download.sh first" >&2
  exit 1
fi

python3 "$RECIPE_DIR/scripts/selftest.py"
python3 "$RECIPE_DIR/scripts/fives_build.py" build "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
