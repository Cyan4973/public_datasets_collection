#!/usr/bin/env bash
# Build exomol_trans_einstein_a_f32 from local files only: classify each of the
# 46 selected datasets by the pinned whole-dataset rules and write one
# little-endian float32 Einstein-A sample per kept dataset, plus the sample
# index and filtered/<id>/dataset_classification.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="exomol_trans_einstein_a_f32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

[ -d "$DATA_ROOT/downloads/$DATASET_ID/trans" ] || {
  echo "FATAL: no local downloads; run download.sh first" >&2
  exit 1
}
python3 -I "$RECIPE_DIR/scripts/exomol_trans.py" build --recipe "$RECIPE_DIR" --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
