#!/usr/bin/env bash
# Independently re-derive the SV-COMP peak-memory samples from the local
# result XMLs (bzip2 CLI + regex decoder) and check bytes, index, policy,
# floors and manifest counts.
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
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

command -v bzip2 >/dev/null || { echo "FATAL: bzip2 CLI required" >&2; exit 1; }
python3 -I "$RECIPE_DIR/scripts/verify_svcomp.py" "$RECIPE_DIR/resources.tsv" "$DL/results" "$DATA_ROOT" "$DATASET_ID" "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
