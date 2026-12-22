#!/usr/bin/env bash
# Build one little-endian uint64 sample of per-run peak memory (bytes) per
# SV-COMP BenchExec execution (verifier x competition year) from the local
# result XMLs fetched by download.sh. Local files only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="sosylab_svcomp_benchexec_run_peak_memory_bytes_u64"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

[[ -d "$DL/results" ]] || { echo "FATAL: $DL/results missing; run download.sh first" >&2; exit 1; }
python3 -I "$RECIPE_DIR/scripts/build_svcomp.py" "$RECIPE_DIR/resources.tsv" "$DL/results" "$DATA_ROOT" "$DATASET_ID"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
