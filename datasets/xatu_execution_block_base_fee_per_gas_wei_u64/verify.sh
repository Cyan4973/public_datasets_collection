#!/usr/bin/env bash
# Verify the monthly base-fee samples: independently re-derive every month from the local chunks by
# grouping blocks on the UTC month of their own block_date_time (not the pinned ranges), cross-check
# each chunk against its parquet footer statistics, assert block contiguity, the EIP-1559 1/8 step
# bound (with the odd-gas-limit integer slack) across the whole window and a minimum above 7 wei, compare bytes, index fields, manifest
# totals and ingest stats, and reject constant or degenerate samples. No network.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="xatu_execution_block_base_fee_per_gas_wei_u64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

# Synthetic self-test of the pure-stdlib ZSTD / Thrift / parquet decoder (incl. OPTIONAL columns).
python3 -I -B "$RECIPE_DIR/scripts/selftest_xatu_pq.py"

python3 -I -B "$RECIPE_DIR/scripts/basefee.py" verify \
  --recipe-dir "$RECIPE_DIR" \
  --downloads "$DATA_ROOT/downloads/$DATASET_ID" \
  --data-root "$DATA_ROOT" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
