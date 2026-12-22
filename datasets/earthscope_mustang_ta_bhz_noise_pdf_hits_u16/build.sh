#!/usr/bin/env bash
# Parse the pinned MUSTANG noise-pdf responses (local files only) and emit one
# little-endian uint16 hits sample (plus aligned int16 power and float32
# frequency auxiliaries) per kept full-coverage station-year, and the index.
set -euo pipefail

DATASET_ID="earthscope_mustang_ta_bhz_noise_pdf_hits_u16"
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

[[ -s "$DL_DIR/responses.tsv" ]] || { echo "responses.tsv missing: run download.sh to completion" >&2; exit 1; }
python3 -I "$RECIPE_DIR/scripts/mustang_pdf.py" selftest
python3 -I "$RECIPE_DIR/scripts/mustang_pdf.py" build \
  --selection "$RECIPE_DIR/selection.tsv" \
  --downloads "$DL_DIR" \
  --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
