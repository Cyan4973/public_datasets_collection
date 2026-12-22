#!/usr/bin/env bash
# Verify: independently re-derive every sample from the local range pieces and
# check bytes, alphabet, index fields, duplicates, floors and manifest totals.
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
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/selftest_h5range.py" > "$LOG_DIR/selftest_h5range.latest.log"
echo "selftest_h5range=ok"
python3 -I "$RECIPE_DIR/scripts/selftest_dssp.py" > "$LOG_DIR/selftest_dssp.latest.log" 2>&1
echo "selftest_dssp=ok"
python3 -I "$RECIPE_DIR/scripts/verify_samples.py" "${PINS[@]}" --data-root "$DATA_ROOT" \
  --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
