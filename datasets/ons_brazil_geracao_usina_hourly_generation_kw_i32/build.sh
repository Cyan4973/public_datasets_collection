#!/usr/bin/env bash
# build for ons_brazil_geracao_usina_hourly_generation_kw_i32; uses only local
# files under $DATA_DIR (run download.sh first).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ons_brazil_geracao_usina_hourly_generation_kw_i32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

# synthetic parser self-tests (no data files) before touching real inputs
python3 -I "$RECIPE_DIR/scripts/selftest_minipq.py"
python3 -I "$RECIPE_DIR/scripts/selftest_ons.py"

python3 -I "$RECIPE_DIR/scripts/ons_build.py" --data-root "$DATA_ROOT" --sources "$RECIPE_DIR/sources.tsv"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
