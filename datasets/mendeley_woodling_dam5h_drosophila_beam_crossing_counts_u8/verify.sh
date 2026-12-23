#!/usr/bin/env bash
# Verify: re-derive every sample with a separate zip reader and parser (which
# also checks CT == C1+C2+C3+C4), byte-compare, and check the index,
# degeneracy rules and manifest totals.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mendeley_woodling_dam5h_drosophila_beam_crossing_counts_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
SAMPLES_DIR="$DATA_ROOT/samples/$DATASET_ID"
INDEX_DIR="$DATA_ROOT/index/$DATASET_ID"
FILTER_DIR="$DATA_ROOT/filtered/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
export PYTHONDONTWRITEBYTECODE=1 DATA_ROOT DOWNLOAD_DIR SAMPLES_DIR INDEX_DIR FILTER_DIR RECIPE_DIR

echo "[$(date -Is)] verify start dataset=$DATASET_ID"
python3 -I -B "$RECIPE_DIR/scripts/selftest.py"
python3 -I -B "$RECIPE_DIR/scripts/dam_verify.py"
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
