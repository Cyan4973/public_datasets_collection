#!/usr/bin/env bash
# Build the DANDI:002181 gap-free current-clamp Vm int16 samples from local files only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dandi_002181_inferior_olive_gapfree_current_clamp_vm_i16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1

python3 -I "$RECIPE_DIR/scripts/io2181.py" selftest
python3 -I "$RECIPE_DIR/scripts/io2181.py" check-metadata \
  --download-dir "$DATA_ROOT/downloads/$DATASET_ID" --selection "$RECIPE_DIR/selection.tsv"
python3 -I "$RECIPE_DIR/scripts/io2181.py" build \
  --data-root "$DATA_ROOT" --selection "$RECIPE_DIR/selection.tsv"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
