#!/usr/bin/env bash
# Decode node/gpu/t_mono_ns/sm_clock_mhz from the downloaded footers + column
# chunks (local files only), check order and integrality, apply the >=80 %
# single-value fill rule, and write one little-endian uint16 MHz sample per kept
# (run, node, gpu) 20 Hz timeline plus the index.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="hf_olmo_power_telemetry_nvml_sm_clock_mhz_u16"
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
python3 -I -B "$RECIPE_DIR/scripts/olmo_sm_clock.py" build --data-root "$DATA_ROOT" \
  --pins "$RECIPE_DIR/pins.tsv" --chunks "$RECIPE_DIR/chunks.tsv"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
