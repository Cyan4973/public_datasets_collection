#!/usr/bin/env bash
# Build little-endian int32 samples of MAVEN IUVS L1A apoapse MUV raw DN
# cubes, one sample per L1A observation file, from local label + primary-HDU
# slice files only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="nasa_pds_maven_iuvs_l1a_apoapse_muv_raw_dn_i32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/selftest_iuvs.py"
if [ ! -f "$DATA_ROOT/downloads/$DATASET_ID/slices.sha256" ]; then
  echo "FATAL: run download.sh first ($DATA_ROOT/downloads/$DATASET_ID/slices.sha256 missing)" >&2
  exit 1
fi
python3 -I "$RECIPE_DIR/scripts/iuvs_l1a.py" build --inventory "$RECIPE_DIR/files.tsv" --data-root "$DATA_ROOT"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
