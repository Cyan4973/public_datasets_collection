#!/usr/bin/env bash
# Build one uint32 sample of test_mileage values per MOT test day from the
# locally downloaded test_result_2010.txt.gz (local files only).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dvsa_mot_test_odometer_mileage_u32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
INPUT="$DATA_ROOT/downloads/$DATASET_ID/test_result_2010.txt.gz"
INPUT_BYTES=1018342757

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

[[ -f "$INPUT" ]] || { echo "FATAL: missing $INPUT; run download.sh first" >&2; exit 1; }
[[ "$(stat -c %s "$INPUT")" == "$INPUT_BYTES" ]] || { echo "FATAL: input size mismatch" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/build_mileage.py" \
  --input "$INPUT" \
  --data-root "$DATA_ROOT" \
  --year 2010

echo "[$(date -Is)] build done dataset=$DATASET_ID"
