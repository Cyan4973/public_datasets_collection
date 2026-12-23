#!/usr/bin/env bash
# Verify per-block EVM remaining-gas traces: independently re-derive every sample from the locally
# fetched Xatu column chunks (direct placement at [transaction][structlog index] instead of the build's
# sort; canonical cross-check, gas-cost identity and gas-limit bound re-implemented), compare bytes,
# index fields (min/max from the stored uint32), manifest totals and ingest stats, and reject constant,
# degenerate, hollow (fits uint16) or below-floor output. No network.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="xatu_evm_structlog_gas_remaining_u32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

python3 -I -B "$REPO_ROOT/datasets/xatu_evm_structlog_program_counter_u16/scripts/selftest_xatu_pq.py"

python3 -I -B "$RECIPE_DIR/scripts/structlog_gas.py" verify \
  --recipe-dir "$RECIPE_DIR" \
  --downloads "$DATA_ROOT/downloads/$DATASET_ID" \
  --data-root "$DATA_ROOT" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
