#!/usr/bin/env bash
# Decode the downloaded dsgrid TEMPO column chunks (local files only) and emit
# one little-endian float64 sample per pinned state partition: the non-null
# `value` rows whose end_use is electricity_ev_l1l2, in stored row order.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="nrel_dsgrid_tempo_ldv_l1l2_charging_load_f64"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I -B "$RECIPE_DIR/scripts/selftest_pq.py"
python3 -I -B "$RECIPE_DIR/scripts/tempo.py" build \
  --states "$RECIPE_DIR/states.tsv" \
  --plan "$RECIPE_DIR/chunks.tsv" \
  --downloads "$DOWNLOAD_DIR" \
  --data-root "$DATA_ROOT"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
