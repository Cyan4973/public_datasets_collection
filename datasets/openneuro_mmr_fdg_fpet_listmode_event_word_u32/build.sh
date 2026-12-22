#!/usr/bin/env bash
# Build one raw little-endian uint32 sample per pinned ds003397 acquisition:
# the PETLINK coincidence event words (bit 31 == 0) of the fixed byte window
# [4 GiB, 4 GiB + 16 MiB) of its listmode.bf, unchanged, in arrival order.
# Tag words (bit 31 == 1) are counted into the index, never emitted.
# Local files only.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="openneuro_mmr_fdg_fpet_listmode_event_word_u32"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY="$RECIPE_DIR/scripts/mmr_lm.py"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

if [[ ! -d "$DOWNLOAD_DIR/windows" || ! -d "$DOWNLOAD_DIR/meta" ]]; then
  echo "ERROR: $DOWNLOAD_DIR/{meta,windows} missing; run download.sh first" >&2
  exit 1
fi
python3 -I -B "$PY" selftest
python3 -I -B "$PY" build --download-dir "$DOWNLOAD_DIR" --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
