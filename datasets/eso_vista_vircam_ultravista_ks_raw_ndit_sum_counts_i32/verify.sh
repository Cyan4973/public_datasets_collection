#!/usr/bin/env bash
# Verify: independently re-decode every downloaded prefix (own FITS walker + byte-wise Rice decoder),
# require byte-identical samples, recompute ZDATASUM from the samples, statistics, index and totals.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="eso_vista_vircam_ultravista_ks_raw_ndit_sum_counts_i32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"
python3 -I -B "$RECIPE_DIR/scripts/verify.py" "$DATA_ROOT" "$RECIPE_DIR"
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
