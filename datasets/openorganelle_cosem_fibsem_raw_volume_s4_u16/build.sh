#!/usr/bin/env bash
# Assemble the pinned COSEM N5 em/fibsem-uint16/s4 volumes into raw
# little-endian uint16 z/y/x samples, one per volume. Local files only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="openorganelle_cosem_fibsem_raw_volume_s4_u16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -B "$RECIPE_DIR/scripts/cosem_n5.py" selftest

# Re-check pins, listings and every block before decoding.
python3 -I "$RECIPE_DIR/scripts/download_helper.py" validate \
  --volumes "$RECIPE_DIR/scripts/volumes.tsv" \
  --download-dir "$DATA_ROOT/downloads/$DATASET_ID"

python3 -B "$RECIPE_DIR/scripts/cosem_n5.py" build \
  --volumes "$RECIPE_DIR/scripts/volumes.tsv" \
  --download-dir "$DATA_ROOT/downloads/$DATASET_ID" \
  --samples-dir "$DATA_ROOT/samples/$DATASET_ID" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
