#!/usr/bin/env bash
# Decode the 25 downloaded LightCone0_heal_Step0440.asdf files (ASDF 'blsc'
# block: blosc1 + zstd + bit shuffle) into raw little-endian uint32 samples,
# one per AbacusSummit base c000 box, plus the sample index. Local files only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="desi_abacussummit_base_lightcone_heal_pixel_u32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I -B "$RECIPE_DIR/scripts/abacus_heal.py" selftest
python3 -I -B "$RECIPE_DIR/scripts/build_samples.py" --data-root "$DATA_ROOT" --pins "$RECIPE_DIR/sources.tsv"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
