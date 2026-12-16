#!/usr/bin/env bash
# Verify awsbc_eth_tx_eip1559_fee_bids_wei_i64 from the pinned local downloads only (no network).
# Re-decodes every pinned partition, re-derives each sample with an independent tuple-key sort,
# compares bytes, index fields (incl. stored-int64 min/max and SHA-256), manifest totals and
# the acceptance floors, and rejects constant or degenerate samples (same missing-value policy
# as build: only transaction_type 2/3/4 kept, legacy 0/1 dropped, any other type or a null fee
# bid on a kept transaction is fatal).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="awsbc_eth_tx_eip1559_fee_bids_wei_i64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

# Synthetic self-test of the pure-stdlib snappy / RLE / thrift / parquet INT64 decoding.
python3 -I -B "$RECIPE_DIR/scripts/selftest_ethpq.py"

python3 -I -B "$RECIPE_DIR/scripts/ethfee.py" verify \
  --resources "$RECIPE_DIR/resources.tsv" \
  --downloads "$DATA_ROOT/downloads/$DATASET_ID" \
  --data-root "$DATA_ROOT" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
