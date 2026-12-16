#!/usr/bin/env bash
# Verify: local files only. Self-tests an independent ZIP/TIFF/LZW decoder
# (scripts/verify_hydrodir.py, no decoding code shared with the builder),
# re-derives every region's valid-cell stream from the pinned zip and compares
# it byte-for-byte with the emitted sample, then re-checks member list and
# CRC32s, the GeoTIFF tags, per-region valid/nodata counts (and agreement
# within 1% with the ACC sibling's valid-cell counts), a 256-way histogram
# (only D8 codes, no 255, all eight directions present, no code >= 80%),
# index fields, sha256 and manifest totals.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hydrosheds_v1_flow_direction_30s_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/verify_hydrodir.py" selftest
python3 -I "$RECIPE_DIR/scripts/verify_hydrodir.py" verify --data-dir "$DATA_ROOT" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
