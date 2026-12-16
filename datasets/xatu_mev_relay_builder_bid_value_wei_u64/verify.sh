#!/usr/bin/env bash
# Verify per-slot MEV relay builder-bid value samples: independently re-derive every sample
# from the locally fetched Xatu column chunks (list sort + adjacent-duplicate removal instead
# of the build's set-based dedup), compare bytes, index fields, manifest totals and skip counts,
# and reject constant / degenerate / below-floor output. No network.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="xatu_mev_relay_builder_bid_value_wei_u64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

# Synthetic self-test of the pure-stdlib ZSTD / Thrift / parquet column-chunk decoder.
python3 -I -B "$RECIPE_DIR/scripts/selftest_xatu_pq.py"

python3 -I -B "$RECIPE_DIR/scripts/xatu_bids.py" verify \
  --recipe-dir "$RECIPE_DIR" \
  --downloads "$DATA_ROOT/downloads/$DATASET_ID" \
  --data-root "$DATA_ROOT" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
