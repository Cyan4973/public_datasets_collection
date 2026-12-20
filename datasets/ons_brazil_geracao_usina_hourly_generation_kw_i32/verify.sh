#!/usr/bin/env bash
# verify for ons_brazil_geracao_usina_hourly_generation_kw_i32; independently
# re-derives every sample from the local downloads (separate parquet column
# path, separate decimal parser, PQU_ id-prefix exclusion), cross-checks the
# 2025_02 sample against the official CSV, and checks index/manifest totals and
# degeneracy. Uses only local files under $DATA_DIR.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ons_brazil_geracao_usina_hourly_generation_kw_i32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/selftest_minipq.py"
python3 -I "$RECIPE_DIR/scripts/selftest_ons.py"
python3 -I "$RECIPE_DIR/scripts/ons_verify.py" --data-root "$DATA_ROOT" \
  --sources "$RECIPE_DIR/sources.tsv" --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
