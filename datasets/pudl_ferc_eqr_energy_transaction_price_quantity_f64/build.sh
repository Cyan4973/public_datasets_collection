#!/usr/bin/env bash
# Build pudl_ferc_eqr_energy_transaction_price_quantity_f64 from the pinned local
# column chunks only (no network): decode the five Parquet columns per row group,
# keep product_name == 'ENERGY' and rate_units == '$/MWH' rows, group them by
# seller_company_id_ferc within each quarter (file order), drop filings with
# < 1,000 rows or a constant price/quantity, and write one little-endian float64
# sample per seller-quarter filing for each of price and transaction_quantity.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="pudl_ferc_eqr_energy_transaction_price_quantity_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

while IFS=$'\t' read -r quarter key _rest; do
  case "$quarter" in ''|'#'*) continue ;; esac
  if [ ! -f "$DOWNLOAD_DIR/$quarter/.complete" ]; then
    echo "ERROR: $quarter not downloaded/validated; run download.sh first"; exit 1
  fi
done < "$RECIPE_DIR/resources.tsv"

python3 -I -B "$RECIPE_DIR/scripts/selftest_eqrpq.py"

rm -rf "$DATA_ROOT/samples/$DATASET_ID" "$DATA_ROOT/index/$DATASET_ID" "$DATA_ROOT/filtered/$DATASET_ID"
mkdir -p "$DATA_ROOT/samples/$DATASET_ID" "$DATA_ROOT/index/$DATASET_ID" "$DATA_ROOT/filtered/$DATASET_ID"

python3 -I -B "$RECIPE_DIR/scripts/eqr.py" build \
  --resources "$RECIPE_DIR/resources.tsv" \
  --downloads "$DOWNLOAD_DIR" \
  --data-root "$DATA_ROOT" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
