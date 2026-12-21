#!/usr/bin/env bash
# Build awsbc_lighter_perp_trade_usdc_notional_i64 from the pinned local downloads only (no network).
# Decodes the five column chunks of every row group of each pinned daily Lighter trades partition,
# keeps perpetual-futures order-book fills (market_id < 1000, trade_type trade/liquidation), checks
# usdc_amount == size * price on every kept row and writes usdc_amount as little-endian int64 in
# native file order (one sample per day).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="awsbc_lighter_perp_trade_usdc_notional_i64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

command -v zstd >/dev/null || { echo "ERROR: the zstd command-line tool is required"; exit 1; }
# Synthetic self-test of the pure-stdlib RLE / thrift / parquet decoding (+ zstd CLI).
python3 -I -B "$RECIPE_DIR/scripts/selftest_lighterpq.py"

python3 -I -B "$RECIPE_DIR/scripts/lighter_trades.py" build \
  --resources "$RECIPE_DIR/resources.tsv" \
  --downloads "$DATA_ROOT/downloads/$DATASET_ID" \
  --data-root "$DATA_ROOT" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
