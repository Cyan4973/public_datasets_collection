#!/usr/bin/env bash
# Build one little-endian float64 sample per kept FlowIPM22 uni_chimera IPM-sequence Laplacian
# (stored lower-triangle value column of uni_chimera_iK_A_NN.mtx) from local tarballs only, streamed
# member by member through tarfile. The primary uni_chimera_iK.mtx (identical to A_01) is never emitted;
# byte-identical and near-duplicate steps are dropped by the rule in scripts/flowipm_mtx.py and README.md.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="suitesparse_flowipm22_uni_chimera_maxflow_ipm_newton_laplacian_values_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
TOOL="$RECIPE_DIR/scripts/flowipm_mtx.py"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I "$TOOL" selftest
python3 -I "$TOOL" check-download --downloads "$DATA_ROOT/downloads/$DATASET_ID"
python3 -I "$TOOL" build \
  --downloads "$DATA_ROOT/downloads/$DATASET_ID" \
  --samples-dir "$DATA_ROOT/samples/$DATASET_ID" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
