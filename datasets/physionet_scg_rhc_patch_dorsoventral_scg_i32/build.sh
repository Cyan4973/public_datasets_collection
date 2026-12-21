#!/usr/bin/env bash
# Emit one little-endian int32 sample per SCG-RHC record (the complete
# patch_ACC_dv channel), from local files only: the pinned headers under
# downloads/<id>/processed_data/ and the columns projected by download.sh under
# extracted/<id>/patch_ACC_dv/. Re-checks header sha256, column sha256,
# length == nsamp, first value == header init, WFDB checksum, degeneracy.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="physionet_scg_rhc_patch_dorsoventral_scg_i32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/scg_rhc.py" build \
  --download-dir "$DATA_ROOT/downloads/$DATASET_ID" \
  --extracted-dir "$DATA_ROOT/extracted/$DATASET_ID" \
  --samples-root "$DATA_ROOT/samples/$DATASET_ID" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
