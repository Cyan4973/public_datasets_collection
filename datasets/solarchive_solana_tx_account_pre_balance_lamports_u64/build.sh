#!/usr/bin/env bash
# Build solarchive_solana_tx_account_pre_balance_lamports_u64 from the pinned local downloads only
# (no network). For every pinned UTC day, decodes the balance_changes.list.element.before column
# chunk of every row group of every part file (file, row-group and row order; list element order
# within each transaction), converts each DECIMAL(38,9) value to an exact uint64 lamport count and
# writes one little-endian uint64 sample per day plus the sample index.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="solarchive_solana_tx_account_pre_balance_lamports_u64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

# Synthetic self-test of the pure-stdlib snappy / RLE / thrift / nested parquet FLBA decoding.
python3 -I -B "$RECIPE_DIR/scripts/selftest_solpq.py"

python3 -I -B "$RECIPE_DIR/scripts/soltx.py" build \
  --files "$RECIPE_DIR/files.tsv" \
  --chunks "$RECIPE_DIR/chunks.tsv" \
  --downloads "$DATA_ROOT/downloads/$DATASET_ID" \
  --data-root "$DATA_ROOT" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
