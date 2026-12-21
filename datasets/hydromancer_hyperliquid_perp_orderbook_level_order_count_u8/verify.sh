#!/usr/bin/env bash
# Verify hydromancer_hyperliquid_perp_orderbook_level_order_count_u8 from the pinned local downloads only (no network).
# Re-checks every footer pin and the schema, re-decodes every chunk, rebuilds the level lists with an
# independent assembler, regroups market-days with dict grouping (not the build's run walk), re-applies
# the same exclusion rules (missing-value policy: null lists / elements / n exclude the market-day;
# empty lists are 0-level sides), re-serializes with struct, and compares every sample byte, every index
# field (min/max from the stored uint8, sha256, level layout), the ingest stats, the manifest totals,
# the 1 GB cap and the acceptance floors. Constant, degenerate or >= 80% single-value samples fail.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hydromancer_hyperliquid_perp_orderbook_level_order_count_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

python3 -I -B "$RECIPE_DIR/scripts/selftest_hlobpq.py"

python3 -I -B "$RECIPE_DIR/scripts/hlob.py" verify \
  --resources "$RECIPE_DIR/resources.tsv" \
  --downloads "$DATA_ROOT/downloads/$DATASET_ID" \
  --data-root "$DATA_ROOT" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
