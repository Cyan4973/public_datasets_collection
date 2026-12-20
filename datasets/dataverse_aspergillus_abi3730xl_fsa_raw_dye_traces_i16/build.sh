#!/usr/bin/env bash
# Build the ABIF DATA1 (sample dye) and DATA4 (ROX ladder) little-endian int16
# samples from the local .fsa files only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dataverse_aspergillus_abi3730xl_fsa_raw_dye_traces_i16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/fsa.py" selftest
python3 -I "$RECIPE_DIR/scripts/fsa.py" check-metadata \
  "$DATA_ROOT/downloads/$DATASET_ID/dataset_version_1.0.json" "$RECIPE_DIR/sources.tsv"
python3 -I "$RECIPE_DIR/scripts/fsa.py" build \
  --data-root "$DATA_ROOT" --sources "$RECIPE_DIR/sources.tsv"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
