#!/usr/bin/env bash
# Independently re-derive every SBE 3plus temperature frequency-word sample
# from the local bags and check bytes, cast policy, index, manifest totals,
# floors, value range and degeneracy.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="r2r_sbe911plus_ctd_sbe3_temperature_frequency_x256_u32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/t_verify.py" \
  --data-root "$DATA_ROOT" --recipe-dir "$RECIPE_DIR" --jobs "${VERIFY_JOBS:-6}"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
