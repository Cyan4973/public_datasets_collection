#!/usr/bin/env bash
# Extract channel 0 (v-acceleration) of every pinned LTMM format-16 record
# from local downloads into one raw little-endian int16 sample per record.
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="physionet_ltmm_dynaport_lower_back_v_accel_i16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

[[ -f "$DATA_ROOT/downloads/$DATASET_ID/download_inventory.json" ]] || {
  echo "missing download inventory; run download.sh first" >&2
  exit 1
}
# Re-run the semantic download checks (headers, selection, sizes) on local files.
python3 "$RECIPE_DIR/scripts/ltmm_download_check.py" --download-dir "$DATA_ROOT/downloads/$DATASET_ID"

python3 "$RECIPE_DIR/scripts/ltmm_build.py" \
  --download-dir "$DATA_ROOT/downloads/$DATASET_ID" \
  --samples-root "$DATA_ROOT/samples/$DATASET_ID" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
