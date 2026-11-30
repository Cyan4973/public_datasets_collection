#!/usr/bin/env bash
# Independently re-derive every AddBiomechanics DYNAMICS-pass sample from the
# local ZIP ranges and check bytes, index rows, policy, scope and manifest totals.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="simtk_addbiomechanics_inverse_dynamics_joint_torque_f64"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_dir=$DATA_DIR"

extra=()
if [ "${SKIP_MANIFEST_TOTALS:-0}" = "1" ]; then extra+=(--skip-manifest-totals); fi
python3 -I "$RECIPE_DIR/scripts/verify_b3d.py" --data-dir "$DATA_DIR" \
  --members "${MEMBERS_TSV:-$RECIPE_DIR/members.tsv}" \
  --expected "${EXPECTED_TSV:-$RECIPE_DIR/expected_trials.tsv}" \
  --manifest "$RECIPE_DIR/manifest.toml" "${extra[@]}"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
