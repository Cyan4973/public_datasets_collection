#!/usr/bin/env bash
# Decode every local nsp10 FAST XTC trajectory and emit its X lattice
# coordinates (round(x_nm * 1000), int16 LE, frame-major) as one sample.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="fah_covid19_nsp10_fast_md_xtc_quantized_x_coord_i16"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

# Decoder self-test against an independent port of the GROMACS compressor.
python3 -I "$RECIPE_DIR/scripts/xtc_selftest.py"

python3 -I "$RECIPE_DIR/scripts/fah_xtc.py" build \
  --sources "$RECIPE_DIR/sources.tsv" \
  --downloads "$DATA_DIR/downloads/$DATASET_ID" \
  --data-root "$DATA_DIR"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
