#!/usr/bin/env bash
# Verify solarchive_solana_tx_account_pre_balance_lamports_u64 from the pinned local downloads only
# (no network). Re-decodes every pinned column chunk, re-derives each sample with an independent
# DECIMAL(38,9) -> uint64 conversion (signed/unsigned 64-bit word split instead of int.from_bytes),
# compares bytes, index fields (stored-uint64 min/max, SHA-256, transaction counts), checks that
# values + null/empty lists equal the footer level-slot count, manifest totals and acceptance floors,
# and rejects degenerate samples (< 1000 distinct values, one value >= 80%, no value above 2^32).
# Same missing-value policy as build: null/empty balance_changes lists contribute no value; a null
# element or null `before`, a negative, non-integral or > uint64 balance is fatal.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="solarchive_solana_tx_account_pre_balance_lamports_u64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

python3 -I -B "$RECIPE_DIR/scripts/selftest_solpq.py"

python3 -I -B "$RECIPE_DIR/scripts/soltx.py" verify \
  --files "$RECIPE_DIR/files.tsv" \
  --chunks "$RECIPE_DIR/chunks.tsv" \
  --downloads "$DATA_ROOT/downloads/$DATASET_ID" \
  --data-root "$DATA_ROOT" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
