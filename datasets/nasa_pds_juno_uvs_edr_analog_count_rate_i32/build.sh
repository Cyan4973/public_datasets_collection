#!/usr/bin/env bash
# Build little-endian int32 samples of the Juno UVS analog detector count rate
# (ANALOG_COUNT_RATE_TABLE.COUNT_RATE), one sample per perijove observation
# product, from the local label + slice files only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="nasa_pds_juno_uvs_edr_analog_count_rate_i32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/selftest_uvs.py"
if [ ! -d "$DATA_ROOT/downloads/$DATASET_ID/slices" ]; then
  echo "FATAL: run download.sh first ($DATA_ROOT/downloads/$DATASET_ID/slices missing)" >&2
  exit 1
fi
python3 -I "$RECIPE_DIR/scripts/uvs_edr.py" build --inventory "$RECIPE_DIR/files.tsv" --data-root "$DATA_ROOT"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
