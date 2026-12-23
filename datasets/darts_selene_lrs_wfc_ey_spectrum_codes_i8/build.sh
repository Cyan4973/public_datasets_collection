#!/usr/bin/env bash
# Local files only: decode the pinned WFC spectrum CDFs written by download.sh
# and emit one raw int8 Ey sample (kept records x 351 frequency bins) per
# kept two-hour file, plus filtered/<id>/selection.tsv and index/<id>/samples.jsonl.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="darts_selene_lrs_wfc_ey_spectrum_codes_i8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

# Parser, refusal and keep-rule self-test on synthetic CDF 2.7 files first.
(cd "$(mktemp -d)" && python3 -I -B "$RECIPE_DIR/scripts/selftest_cdf2.py")

[[ -s "$DATA_ROOT/downloads/$DATASET_ID/validation.tsv" ]] || {
  echo "missing validation.tsv: run download.sh first" >&2; exit 1; }

python3 -I -B "$RECIPE_DIR/scripts/selene_wfc.py" build --repo-root "$REPO_ROOT" \
  --data-dir "$DATA_DIR" --sources "$RECIPE_DIR/sources.tsv"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
