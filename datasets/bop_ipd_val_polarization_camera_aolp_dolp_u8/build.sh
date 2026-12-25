#!/usr/bin/env bash
# Decode the 88 pinned IPD validation cam1 polarization PNGs (44 AoLP + 44 DoLP; local files only)
# into raw uint8 3840x2160 frames, one sample per frame, in two series (aolp_cam1_u8, dolp_cam1_u8),
# plus samples.jsonl and ingest statistics. Codes are written exactly as stored (no AoLP unwrap/remap).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="bop_ipd_val_polarization_camera_aolp_dolp_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/ipdpol.py" selftest
python3 -I "$RECIPE_DIR/scripts/ipdpol.py" build --table "$RECIPE_DIR/scripts/members.tsv" --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
