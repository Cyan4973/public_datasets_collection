#!/usr/bin/env bash
# Build uint64 LE samples (one per drive model x SMART attribute x first-of-month
# snapshot) from the locally range-fetched Drive Stats members. Local files only.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="backblaze_drivestats_seagate_smart_lba_counters_u64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"
python3 -I "$RECIPE_DIR/scripts/bbzip.py" selftest
rm -rf "$DATA_ROOT/samples/$DATASET_ID" "$DATA_ROOT/index/$DATASET_ID"
python3 -I "$RECIPE_DIR/scripts/build_samples.py" --data-root "$DATA_ROOT" --members "$RECIPE_DIR/scripts/members.tsv"
echo "[$(date -Is)] build done"
