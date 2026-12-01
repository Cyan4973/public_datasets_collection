#!/usr/bin/env bash
# Build the NuevoSono IVUS RF frame samples from local files only: decode the
# 2-3 downloaded raw_data chunks of each planned frame (blosc: zstd CLI +
# pure-Python bit-unshuffle, typesize 4), concatenate them in A-line order,
# drop the HDF5 chunk padding past row n_tx, and write the frame unchanged as
# little-endian float32 (n_tx x 8192). See README.md and scripts/build_samples.py.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="hf_openhrf_nuevosono_porcine_ivus_rf_f32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"
command -v zstd >/dev/null || { echo "FATAL: zstd not found" >&2; exit 1; }
[ -s "$DATA_ROOT/downloads/$DATASET_ID/plan.tsv" ] || { echo "FATAL: run download.sh first" >&2; exit 1; }
python3 "$RECIPE_DIR/scripts/selftest.py"
python3 "$RECIPE_DIR/scripts/build_samples.py" "$RECIPE_DIR" "$DATA_ROOT"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
