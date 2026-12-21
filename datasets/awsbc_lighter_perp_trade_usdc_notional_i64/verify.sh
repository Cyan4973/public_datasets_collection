#!/usr/bin/env bash
# Verify awsbc_lighter_perp_trade_usdc_notional_i64 from the pinned local downloads only (no network).
# Re-decodes every pinned partition, re-derives each sample with an independent column-wise
# filter (same policy as build: perp market_id < 1000 and trade_type trade/liquidation kept,
# outcome/spot markets and deleverage/market-settlement rows dropped, any null, unknown
# trade_type, market_id in 500..999 or >= 4096, or usdc_amount != size * price on a kept row is
# fatal), compares bytes, index fields (incl. stored-int64 min/max and SHA-256), manifest totals
# and the acceptance floors, and rejects constant or degenerate samples.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="awsbc_lighter_perp_trade_usdc_notional_i64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

command -v zstd >/dev/null || { echo "ERROR: the zstd command-line tool is required"; exit 1; }
python3 -I -B "$RECIPE_DIR/scripts/selftest_lighterpq.py"

python3 -I -B "$RECIPE_DIR/scripts/lighter_trades.py" verify \
  --resources "$RECIPE_DIR/resources.tsv" \
  --downloads "$DATA_ROOT/downloads/$DATASET_ID" \
  --data-root "$DATA_ROOT" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
