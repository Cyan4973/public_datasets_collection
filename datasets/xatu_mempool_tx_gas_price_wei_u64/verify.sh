#!/usr/bin/env bash
# Verify per-day Amsterdam-sentry mempool gas_price samples: independently re-derive every sample
# from the locally fetched Xatu column chunks (index-based sentry selection and '<QQ' upper-half
# check instead of the build's zip / int.from_bytes path), compare bytes, index fields, manifest
# totals and ingest stats, and reject constant / degenerate / spam-dominated / below-floor output.
# No network.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="xatu_mempool_tx_gas_price_wei_u64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

# Synthetic self-test of the pure-stdlib ZSTD / Thrift / parquet column-chunk decoder.
python3 -I -B "$RECIPE_DIR/scripts/selftest_xatu_pq.py"

python3 -I -B "$RECIPE_DIR/scripts/mempool_gp.py" verify \
  --recipe-dir "$RECIPE_DIR" \
  --downloads "$DATA_ROOT/downloads/$DATASET_ID" \
  --data-root "$DATA_ROOT" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
