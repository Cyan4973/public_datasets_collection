#!/usr/bin/env bash
# Build: decode every pinned trajectory's /<domain>/<T>/<r>/dssp vlen-string
# dataset from the local range pieces (strict metadata re-walk, 16-byte
# references -> GCOL objects -> one ASCII DSSP byte each) and write one raw
# uint8 sample per trajectory plus the sample index.  Local files only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="hf_mdcath_md_trajectory_dssp_secondary_structure_codes_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PINS=(--sources "$RECIPE_DIR/sources.tsv" --trajectories "$RECIPE_DIR/trajectories.tsv"
  --meta-ranges "$RECIPE_DIR/meta_ranges.tsv")
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/selftest_h5range.py" > "$LOG_DIR/selftest_h5range.latest.log"
echo "selftest_h5range=ok"
python3 -I "$RECIPE_DIR/scripts/selftest_dssp.py" > "$LOG_DIR/selftest_dssp.latest.log" 2>&1
echo "selftest_dssp=ok"
python3 -I "$RECIPE_DIR/scripts/mdcath_dssp.py" build "${PINS[@]}" --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
