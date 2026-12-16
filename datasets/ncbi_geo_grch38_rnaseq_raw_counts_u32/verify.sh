#!/usr/bin/env bash
# Verify: local files only. Re-runs the self-test, then re-derives every sample
# from the pinned matrices with a separate streaming byte-level parser
# (row-major table, de-interleaved by stride), re-applies the same selection and
# missing-value rules, compares every sample byte for byte, recomputes the index
# statistics, rejects degenerate samples, and checks the manifest totals
# (scripts/rnaseq_counts.py verify).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ncbi_geo_grch38_rnaseq_raw_counts_u32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/rnaseq_counts.py" selftest
python3 -I "$RECIPE_DIR/scripts/rnaseq_counts.py" verify --data-dir "$DATA_ROOT" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
