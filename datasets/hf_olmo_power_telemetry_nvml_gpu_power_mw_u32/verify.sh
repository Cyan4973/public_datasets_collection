#!/usr/bin/env bash
# Independently re-derive every trace from the local footers + column chunks
# (decimal-string milliwatt conversion, index-range split), byte-compare all
# samples, recompute every index field, re-derive the run selection from the
# catalog, reject degenerate/duplicate/stray samples and check manifest counts.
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
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

python3 -I -B "$RECIPE_DIR/scripts/selftest_olmopq.py"
python3 -I -B "$RECIPE_DIR/scripts/olmo_gpu_power.py" verify --data-root "$DATA_ROOT" \
  --pins "$RECIPE_DIR/pins.tsv" --chunks "$RECIPE_DIR/chunks.tsv" --manifest "$RECIPE_DIR/manifest.toml"
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
