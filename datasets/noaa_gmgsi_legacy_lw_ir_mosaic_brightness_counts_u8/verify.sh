#!/usr/bin/env bash
# Independently re-decode every pinned source file (direct compact-link walk,
# zip-based un-shuffle, is_integer/range test and band-by-band assembler
# instead of the scatter path used by build), byte-compare each sample, and
# re-check index rows, degeneracy profile (constant, zero-outage or
# blank-stripe mosaics are fatal), floors, cap, diurnal coverage and manifest.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="noaa_gmgsi_legacy_lw_ir_mosaic_brightness_counts_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/gmgsi.py" selftest
python3 -I "$RECIPE_DIR/scripts/gmgsi.py" verify \
  --recipe "$RECIPE_DIR" \
  --downloads "$DATA_ROOT/downloads/$DATASET_ID" \
  --data-root "$DATA_ROOT"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
