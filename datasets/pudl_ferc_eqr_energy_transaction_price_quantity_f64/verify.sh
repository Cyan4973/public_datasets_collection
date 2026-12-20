#!/usr/bin/env bash
# Verify pudl_ferc_eqr_energy_transaction_price_quantity_f64 from the pinned local
# downloads only (no network). Re-decodes every pinned quarter, re-derives each
# seller-quarter filing with an independent flat-array + counting-sort grouping,
# applies the same missing-value and filing policy as build (ENERGY + $/MWH only;
# null seller / null or non-finite price or quantity rows dropped; filings with
# < 1,000 rows or a constant series dropped), and compares sample bytes, index
# fields (stored-float64 min/max, SHA-256), paired price/quantity boundaries,
# manifest totals and the acceptance floors; rejects constant samples.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="pudl_ferc_eqr_energy_transaction_price_quantity_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

python3 -I -B "$RECIPE_DIR/scripts/selftest_eqrpq.py"

python3 -I -B "$RECIPE_DIR/scripts/eqr.py" verify \
  --resources "$RECIPE_DIR/resources.tsv" \
  --downloads "$DATA_ROOT/downloads/$DATASET_ID" \
  --data-root "$DATA_ROOT" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
