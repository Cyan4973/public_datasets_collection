#!/usr/bin/env bash
# Build: decode the 1,280 m/z channel TIFFs from the locally downloaded zip byte
# runs and emit each image's stored 8-bit indices as one raw uint8 sample.
# Local files only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nist_mds2_2719_iontof_tofsims_ion_image_index_u8"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

for f in "$DL/cd.bin" "$DL/readme.txt" "$DL/rmm_record.json"; do
  [ -s "$f" ] || { echo "FATAL: missing $f (run download.sh first)" >&2; exit 1; }
done

python3 -I -B "$RECIPE_DIR/scripts/selftest.py"
python3 -I -B "$RECIPE_DIR/scripts/tofsims.py" check-readme --file "$DL/readme.txt"
python3 -I -B "$RECIPE_DIR/scripts/tofsims.py" check-rmm --file "$DL/rmm_record.json"
python3 -I -B "$RECIPE_DIR/scripts/tofsims.py" build \
  --cd "$DL/cd.bin" --runs "$DL/runs" \
  --samples "$DATA_ROOT/samples/$DATASET_ID" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/build_stats.json" \
  --data-root "$DATA_ROOT"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
