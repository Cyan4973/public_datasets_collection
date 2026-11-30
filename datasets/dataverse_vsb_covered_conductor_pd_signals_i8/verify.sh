#!/usr/bin/env bash
# Independently re-decode the 16 prefixes (stdlib tarfile stream reader) and
# check every sample, the index, the manifest counts and degeneracy rules.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dataverse_vsb_covered_conductor_pd_signals_i8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PREFIX_BYTES=10000000

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/verify_samples.py" "$RECIPE_DIR" "$DATA_ROOT" "$PREFIX_BYTES"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
