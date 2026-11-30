#!/usr/bin/env bash
# Build AddBiomechanics DYNAMICS-pass [T,23] float64 trial tensors from the
# locally downloaded ZIP member ranges (no network, nothing inflated to disk).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="simtk_addbiomechanics_inverse_dynamics_joint_torque_f64"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
MEMBERS_TSV="${MEMBERS_TSV:-$RECIPE_DIR/members.tsv}"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_dir=$DATA_DIR"

python3 -I "$RECIPE_DIR/scripts/build_b3d.py" --data-dir "$DATA_DIR" --members "$MEMBERS_TSV" \
  --expected "${EXPECTED_TSV:-$RECIPE_DIR/expected_trials.tsv}"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
