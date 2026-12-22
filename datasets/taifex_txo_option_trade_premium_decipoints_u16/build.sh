#!/usr/bin/env bash
# Local-only build: decode every validated TAIFEX daily per-trade CSV listed in
# downloads/<id>/sources.tsv and emit the TXO option trade premiums (deci-points) as one
# raw uint16 little-endian sample per trading day.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="taifex_txo_option_trade_premium_decipoints_u16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"
python3 -I "$RECIPE_DIR/scripts/taifex_txo.py" selftest
python3 -I "$RECIPE_DIR/scripts/taifex_txo.py" build --data-root "$DATA_ROOT"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
