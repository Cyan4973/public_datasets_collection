#!/usr/bin/env bash
# Local-only build: decode the 191 downloaded NIfTI-1 float32 Z maps and emit
# each map's voxels unchanged as one raw little-endian float32 sample.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="neurovault_c1435_fsl_feat_subject_zstat_map_f32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

if [[ ! -s "$DATA_ROOT/downloads/$DATASET_ID/checksums.tsv" ]]; then
  echo "missing $DATA_ROOT/downloads/$DATASET_ID/checksums.tsv; run download.sh first" >&2
  exit 1
fi

python3 -I "$RECIPE_DIR/scripts/nv_zstat.py" selftest
python3 -I "$RECIPE_DIR/scripts/nv_zstat.py" build \
  --selection "$RECIPE_DIR/selection.tsv" \
  --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
