#!/usr/bin/env bash
# Independently re-derive the selection and every sample (own SPM walker, own
# binary16 decode, own copy of the drop policy) and check index, manifest,
# floors and cap; fails on any mismatch or degenerate output.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="supertuxkart_spm_track_mesh_texcoord_u_f16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"
export PYTHONDONTWRITEBYTECODE=1
[[ -f "$DATA_ROOT/downloads/$DATASET_ID/selection.tsv" ]] || { echo "FATAL: run download.sh first" >&2; exit 1; }
python3 -I "$RECIPE_DIR/scripts/selftest.py"
python3 -I "$RECIPE_DIR/scripts/verify.py" --data-dir "$DATA_ROOT" --recipe-dir "$RECIPE_DIR"
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
