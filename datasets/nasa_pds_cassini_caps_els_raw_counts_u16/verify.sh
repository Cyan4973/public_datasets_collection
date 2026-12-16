#!/usr/bin/env bash
# Verify: independent re-decode of every local product, byte-exact comparison
# with the emitted samples, index/hash/manifest and degeneracy checks
# (see scripts/verify.py).
set -euo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_pds_cassini_caps_els_raw_counts_u16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"
python3 -I -B "$RECIPE_DIR/scripts/verify.py" --data-root "$DATA_ROOT" --recipe-dir "$RECIPE_DIR"
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
