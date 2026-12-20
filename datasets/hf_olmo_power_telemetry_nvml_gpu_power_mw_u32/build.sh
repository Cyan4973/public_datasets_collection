#!/usr/bin/env bash
# Decode node/gpu/power_w from the downloaded footers + column chunks (local
# files only), convert watts to exact integer milliwatts and write one
# little-endian uint32 sample per (run, node, gpu) 50 Hz trace plus the index.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="hf_olmo_power_telemetry_nvml_gpu_power_mw_u32"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I -B "$RECIPE_DIR/scripts/selftest_olmopq.py"
[[ -f "$DATA_ROOT/downloads/$DATASET_ID/catalog/runs.parquet" ]] \
  || { echo "FATAL: missing catalog/runs.parquet (run download.sh first)" >&2; exit 1; }
python3 -I -B "$RECIPE_DIR/scripts/olmo_gpu_power.py" build --data-root "$DATA_ROOT" \
  --pins "$RECIPE_DIR/pins.tsv" --chunks "$RECIPE_DIR/chunks.tsv"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
