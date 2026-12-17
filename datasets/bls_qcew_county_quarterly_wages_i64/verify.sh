#!/usr/bin/env bash
# Independently re-derive every county sample (whole-buffer member read,
# line-by-line parse, same disclosed-rows-only policy, every county member emitted)
# and check bytes, index fields, emitted-county set, degeneracy, fill, floors
# and manifest totals.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="bls_qcew_county_quarterly_wages_i64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"
python3 -I "$RECIPE_DIR/scripts/verify_qcew.py" --data-root "$DATA_ROOT" --manifest "$RECIPE_DIR/manifest.toml"
echo "[$(date -Is)] verify done"
