#!/usr/bin/env bash
# Build monthly Ethereum mainnet base-fee-per-gas samples (uint64 wei) from the locally downloaded
# Xatu canonical_execution_block parquet chunks only (no network). One file per UTC calendar month
# (months.tsv pins the first and last block of each month), values in block order.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="xatu_execution_block_base_fee_per_gas_wei_u64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

# Synthetic self-test of the pure-stdlib ZSTD / Thrift / parquet decoder (incl. OPTIONAL columns).
python3 -I -B "$RECIPE_DIR/scripts/selftest_xatu_pq.py"

python3 -I -B "$RECIPE_DIR/scripts/basefee.py" build \
  --recipe-dir "$RECIPE_DIR" \
  --downloads "$DATA_ROOT/downloads/$DATASET_ID" \
  --data-root "$DATA_ROOT" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
