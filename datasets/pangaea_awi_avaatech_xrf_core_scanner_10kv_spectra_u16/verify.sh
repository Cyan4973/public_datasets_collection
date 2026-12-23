#!/usr/bin/env bash
# Independently re-derive every sample from the downloaded spans (sequential
# local-header walk, own .spe parser) and check bytes, index fields, manifest
# totals and degeneracy (scripts/xrf_verify.py).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="pangaea_awi_avaatech_xrf_core_scanner_10kv_spectra_u16"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"
python3 -I "$RECIPE_DIR/scripts/xrf_verify.py" "$DATA_ROOT" "$RECIPE_DIR"
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
