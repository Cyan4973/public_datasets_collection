#!/usr/bin/env bash
# Verify hydromancer_hyperliquid_perp_fill_realized_pnl_i64 from the pinned local downloads only (no network).
# Re-checks every footer pin and the realized_pnl schema, re-decodes every chunk with an independent
# big-endian conversion, compares sample bytes, index fields (stored-int64 min/max, SHA-256,
# value_count = footer num_rows), ingest stats, manifest totals, the 1 GB cap and the acceptance
# floors, and rejects constant or degenerate samples. Missing-value policy as build: the column is
# REQUIRED, so any null, level bytes or count mismatch is fatal; nothing is filtered.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hydromancer_hyperliquid_perp_fill_realized_pnl_i64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

# Synthetic self-test of the pure-stdlib snappy / RLE / thrift / parquet FLBA DECIMAL decoding.
python3 -I -B "$RECIPE_DIR/scripts/selftest_hlpq.py"

python3 -I -B "$RECIPE_DIR/scripts/hlpnl.py" verify \
  --resources "$RECIPE_DIR/resources.tsv" \
  --downloads "$DATA_ROOT/downloads/$DATASET_ID" \
  --data-root "$DATA_ROOT" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
