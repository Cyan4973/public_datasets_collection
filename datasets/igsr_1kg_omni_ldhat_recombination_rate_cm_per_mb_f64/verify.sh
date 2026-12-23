#!/usr/bin/env bash
# Independently re-derive every sample from the local OMNI LDhat tars (raw
# ustar walk + zlib, separate parser) and check bytes, missing-value policy,
# index fields, the 20 x 22 scope, degeneracy and the manifest totals.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="igsr_1kg_omni_ldhat_recombination_rate_cm_per_mb_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/omni_verify.py" self-test
python3 -I "$RECIPE_DIR/scripts/omni_verify.py" verify "$DATA_ROOT"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
