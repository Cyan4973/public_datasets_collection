#!/usr/bin/env bash
# Build one little-endian uint32 sample per (year 2018-2023, Salgslag in
# {2,3,4,6}): Produktvekt of every sales-note (sluttseddel) line in published
# row order, in integer 10 g units. Local files only.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="fiskeridir_landing_notes_product_weight_10g_u32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"
PY="$RECIPE_DIR/scripts/fangst.py"
python3 -I "$PY" selftest
for y in 2018 2019 2020 2021 2022 2023; do
  python3 -I "$PY" validate-zip --file "$DATA_ROOT/downloads/$DATASET_ID/fangstdata_$y.csv.zip" \
    --year "$y" --recipe-dir "$RECIPE_DIR"
done
rm -rf "$DATA_ROOT/samples/$DATASET_ID" "$DATA_ROOT/index/$DATASET_ID"
python3 -I "$PY" build --data-root "$DATA_ROOT" --recipe-dir "$RECIPE_DIR"
echo "[$(date -Is)] build done"
