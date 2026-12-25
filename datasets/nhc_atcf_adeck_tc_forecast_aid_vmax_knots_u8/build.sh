#!/usr/bin/env bash
# Build: local files only. Runs the parser self-test, then for each of the 768
# pinned a-decks (sources.tsv order) gunzips it, extracts VMAX per unique
# (DTG, TECH, TAU) forecast point in stored order with the rights-hygiene aid
# exclusion, writes one raw uint8 sample per storm, the sample index and
# filtered/<id>/build_stats.json (skip/exclusion/duplicate counts, histogram).
# VMAX outside 0..255 is never clipped: the line is skipped, counted and logged;
# an aid with > 5 % such lines in a storm file is dropped for that file; more
# than 0.05 % such lines over the whole build is fatal (scripts/atcf.py build).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nhc_atcf_adeck_tc_forecast_aid_vmax_knots_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/atcf.py" selftest
python3 -I "$RECIPE_DIR/scripts/atcf.py" build --data-dir "$DATA_ROOT" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
