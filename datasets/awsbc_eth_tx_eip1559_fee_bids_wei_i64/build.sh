#!/usr/bin/env bash
# Build awsbc_eth_tx_eip1559_fee_bids_wei_i64 from the pinned local downloads only (no network).
# Decodes the five INT64 column chunks of every row group of each pinned daily partition,
# orders transactions by (block_number, transaction_index), keeps transaction_type 2/3/4 and
# writes their max_priority_fee_per_gas as little-endian int64 (one sample per day).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="awsbc_eth_tx_eip1559_fee_bids_wei_i64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

# Synthetic self-test of the pure-stdlib snappy / RLE / thrift / parquet INT64 decoding.
python3 -I -B "$RECIPE_DIR/scripts/selftest_ethpq.py"

python3 -I -B "$RECIPE_DIR/scripts/ethfee.py" build \
  --resources "$RECIPE_DIR/resources.tsv" \
  --downloads "$DATA_ROOT/downloads/$DATASET_ID" \
  --data-root "$DATA_ROOT" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
