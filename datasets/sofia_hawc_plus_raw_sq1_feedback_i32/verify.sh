#!/usr/bin/env bash
# Independently re-derive every SQ1Feedback sample from the local RAW FITS files and check
# bytes, checksums, index metadata, value statistics, degeneracy and manifest totals.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="sofia_hawc_plus_raw_sq1_feedback_i32"
FILES_TSV="${FILES_TSV:-$RECIPE_DIR/files.tsv}"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

manifest_args=()
if [ "$FILES_TSV" = "$RECIPE_DIR/files.tsv" ]; then
  manifest_args=("$RECIPE_DIR/manifest.toml")
fi
python3 -I "$RECIPE_DIR/scripts/verify_hawc.py" "$DATA_ROOT" "$FILES_TSV" "${manifest_args[@]}"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
