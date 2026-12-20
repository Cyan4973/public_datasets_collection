#!/usr/bin/env bash
# Verify the daily withdrawal-amount samples: re-check every downloaded chunk against its accepted sha256,
# re-derive each day through an independent ordering path (group rows by slot, sort each block by
# withdrawal_index), compare the stored bytes, index fields, ingest stats and manifest totals, check footer
# statistics, zero UInt128 high bytes, positive amounts, <= 16 withdrawals per block, and reject constant,
# low-distinct (< 1000) or >= 80%-single-value samples. No network.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="xatu_beacon_withdrawal_amount_gwei_u64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

# Synthetic self-test of the pure-stdlib parquet reader (incl. unsigned INT32 and FLBA(16) UInt128).
python3 -I -B "$RECIPE_DIR/scripts/selftest_xatu_pq.py"

python3 -I -B "$RECIPE_DIR/scripts/withdrawals.py" verify \
  --recipe-dir "$RECIPE_DIR" \
  --downloads "$DATA_ROOT/downloads/$DATASET_ID" \
  --data-root "$DATA_ROOT" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
