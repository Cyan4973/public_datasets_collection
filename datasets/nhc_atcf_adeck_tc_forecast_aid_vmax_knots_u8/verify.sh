#!/usr/bin/env bash
# Verify: local files only. Re-runs the parser self-test, then re-derives every
# sample from its pinned .dat.gz (size, and SHA-256 when pinned, re-checked)
# with an independent text parser and requires byte equality; re-checks index
# fields, SHA-256 and min/max; rejects constant (>= 100 values) or duplicate
# samples, a global mode share >= 0.8, < 50 distinct values, a median < 1,000
# values, < 10,000 values in total, stray sample files, and totals that differ
# from manifest.toml (scripts/atcf.py verify).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nhc_atcf_adeck_tc_forecast_aid_vmax_knots_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/atcf.py" selftest
python3 -I "$RECIPE_DIR/scripts/atcf.py" verify --data-dir "$DATA_ROOT" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
