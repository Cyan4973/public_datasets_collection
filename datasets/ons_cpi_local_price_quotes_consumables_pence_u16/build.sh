#!/usr/bin/env bash
# Build one little-endian uint16 sample of integer-pence price quotes per
# collection month from the local ONS price-quote files.  Local files only.
#
# Missing-value policy (identical in verify.sh): rows outside item-id groups
# 21/22/31/32 are not used; within them an empty PRICE is dropped as missing,
# PRICE == 0 (ONS invalid-quote placeholder) is dropped, a PRICE that is not
# an exact multiple of 1p is dropped as off-lattice (fatal above 0.1% of a
# month's nonzero kept quotes; 5% in 2020-08..2021-09, when ONS files carry
# computed 3-decimal catering prices), and a negative PRICE or a value > 65535 pence
# is fatal.  Rows keep source file order within each month.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="ons_cpi_local_price_quotes_consumables_pence_u16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"
python3 -I "$RECIPE_DIR/scripts/ons_quotes.py" build --data-root "$DATA_ROOT" --recipe-dir "$RECIPE_DIR"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
