#!/usr/bin/env bash
# Build one int16 LE sample per trading day (prices of all executed OMIE
# continuous-intraday trades, euro-cents, file order) from the local monthly
# trades zips. Local files only. Days with any price outside int16 are
# excluded whole and listed in filtered/<id>/build_summary.json.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="omie_mic_continuous_intraday_trade_price_centi_i16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"
python3 -I "$RECIPE_DIR/scripts/omie_mic.py" build --data-root "$DATA_ROOT" --sources "$RECIPE_DIR/sources.tsv"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
