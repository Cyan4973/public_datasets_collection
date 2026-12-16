#!/usr/bin/env bash
# Verify hyperliquid_btc_l2book_level_size_price_u32 from the pinned local downloads only (no network).
# Re-checks each download's pinned size/SHA-256, re-decodes it (and cross-checks the pure-python
# LZ4 output against the lz4 CLI when installed), re-derives both series with decimal.Decimal
# independently of the build parser, compares sample bytes, index fields (stored uint32 min/max,
# SHA-256), ladder layout, manifest totals and floors, and rejects constant or degenerate samples
# (same missing-value policy as build: nothing is imputed or skipped, violations are fatal).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hyperliquid_btc_l2book_level_size_price_u32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

python3 -I -B "$RECIPE_DIR/scripts/selftest_lz4.py"
python3 -I -B "$RECIPE_DIR/scripts/selftest_l2book.py"

python3 -I -B "$RECIPE_DIR/scripts/l2book.py" verify \
  --resources "$RECIPE_DIR/resources.tsv" \
  --downloads "$DATA_ROOT/downloads/$DATASET_ID" \
  --data-root "$DATA_ROOT" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
