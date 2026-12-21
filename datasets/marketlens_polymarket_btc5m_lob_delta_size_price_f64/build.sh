#!/usr/bin/env bash
# Decode market_id / platform_timestamp_ms / size from the local
# deltas.parquet (all 984 row groups), cut the stored row order at market_id
# changes (each of the 288 markets must form exactly one contiguous block, in
# markets.parquet open-time order, with non-decreasing timestamps) and write
# one raw little-endian float64 sample of `size` per market plus the index.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="marketlens_polymarket_btc5m_lob_delta_size_price_f64"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

for f in README.md markets.parquet deltas.parquet; do
  [[ -f "$DATA_ROOT/downloads/$DATASET_ID/$f" ]] \
    || { echo "FATAL: missing downloads/$DATASET_ID/$f (run download.sh first)" >&2; exit 1; }
done
python3 -I -B "$RECIPE_DIR/scripts/selftest_olmopq.py"
python3 -I -B "$RECIPE_DIR/scripts/polymarket_size.py" preflight --data-root "$DATA_ROOT"
python3 -I -B "$RECIPE_DIR/scripts/polymarket_size.py" build --data-root "$DATA_ROOT"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
