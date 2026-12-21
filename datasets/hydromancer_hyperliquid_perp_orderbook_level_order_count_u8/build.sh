#!/usr/bin/env bash
# Build hydromancer_hyperliquid_perp_orderbook_level_order_count_u8 from the pinned local downloads only (no network).
# Decodes the coin, dex, time, bids.list.element.n and asks.list.element.n column chunks of every row
# group of each pinned orderbooks_perps day file, groups rows into (dex='hyperliquid', coin) market-days,
# applies the documented exclusion rules (scripts/hlob.py docstring, README) and writes, per kept
# market-day, the 1,440 snapshots' bid level order counts then ask level order counts as uint8.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hydromancer_hyperliquid_perp_orderbook_level_order_count_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

# Synthetic self-test of the pure-stdlib thrift / RLE / ZSTD / nested parquet decoding.
python3 -I -B "$RECIPE_DIR/scripts/selftest_hlobpq.py"

python3 -I -B "$RECIPE_DIR/scripts/hlob.py" build \
  --resources "$RECIPE_DIR/resources.tsv" \
  --downloads "$DATA_ROOT/downloads/$DATASET_ID" \
  --data-root "$DATA_ROOT" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
