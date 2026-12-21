#!/usr/bin/env bash
# Independently re-derive every residual sample from the local C3D files
# (separate parameter walker and array-based decoder, no import of c3d.py),
# re-derive the drop set, and check index, sample directory and manifest totals.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_hudsonburke_rat_hindlimb_vicon_c3d_marker_residual_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/selftest.py"
if ! head -n 12 "$DATA_ROOT/downloads/$DATASET_ID/README.md" | grep -qx 'license: mit'; then
  echo "VERIFY FAIL: dataset card lacks 'license: mit'" >&2
  exit 1
fi
python3 -I "$RECIPE_DIR/scripts/verify_residuals.py" "$DATA_ROOT" "$RECIPE_DIR/sources.tsv" "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
