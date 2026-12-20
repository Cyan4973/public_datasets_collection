#!/usr/bin/env bash
# Decode the downloaded data.N ASDF blocks (abacusutils blosc/zstd framing)
# of the pinned AbacusSummit small boxes into raw little-endian uint32
# samples, one per box, plus the sample index. Local files only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="desi_abacussummit_small_compaso_halo_npart_u32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I -B "$RECIPE_DIR/scripts/abacus_asdf.py" selftest
python3 -I -B "$RECIPE_DIR/scripts/build_samples.py" --data-root "$DATA_ROOT" --pins "$RECIPE_DIR/sources.tsv"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
