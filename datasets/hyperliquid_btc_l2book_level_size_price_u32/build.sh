#!/usr/bin/env bash
# Build hyperliquid_btc_l2book_level_size_price_u32 from the pinned local downloads only (no network).
# Decodes each of the 120 hourly BTC l2Book LZ4 frames (pure stdlib), parses every snapshot and
# writes one little-endian uint32 sample per hourly file for level_size_lots (1e-5 BTC lots) and
# level_price_usd (USD), in native ladder order (20 bids best->worst, then 20 asks best->worst).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hyperliquid_btc_l2book_level_size_price_u32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I -B "$RECIPE_DIR/scripts/selftest_lz4.py"
python3 -I -B "$RECIPE_DIR/scripts/selftest_l2book.py"

python3 -I -B "$RECIPE_DIR/scripts/l2book.py" build \
  --resources "$RECIPE_DIR/resources.tsv" \
  --downloads "$DATA_ROOT/downloads/$DATASET_ID" \
  --data-root "$DATA_ROOT" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
