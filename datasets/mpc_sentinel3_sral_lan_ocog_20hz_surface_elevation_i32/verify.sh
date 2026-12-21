#!/usr/bin/env bash
# Independently re-decode every source file (creation-order link index,
# streaming inflate, lane-wise un-shuffle into array('i'), element-indexed
# chunk placement; no code shared with s3lan.py beyond the h5lite metadata
# walk), drop fill the same way, byte-compare each sample, and re-check the
# missing-value policy, degeneracy, index rows, plan coverage and manifest
# totals.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mpc_sentinel3_sral_lan_ocog_20hz_surface_elevation_i32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"
export PYTHONDONTWRITEBYTECODE=1

python3 "$RECIPE_DIR/scripts/verify_lan.py" --data-root "$DATA_ROOT" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
