#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="usgs_sciencebase_mala_gx_hdr_gpr_rd7_trace_i32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
printf '%s  %s\n' be1cf7803eab3c11aa11d351e91b694c "$DL_DIR/raw_450-MHz_GPR_near_LosPlanes_BCS_MX.zip" | md5sum --check --status \
  || { echo "ERROR: source zip MD5 mismatch" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/gx_rd7.py" verify --data-root "$DATA_ROOT" \
  --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
