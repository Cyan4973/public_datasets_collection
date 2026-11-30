#!/usr/bin/env bash
# Independently verify the ULMShare L22-14v IQ frame samples from local files:
# re-resolve every chunk from the cached HDF5 metadata, spot-check 4096 values
# per frame bit by bit from the zstd-decompressed bit planes, recompute all
# statistics, content rules and index fields, and check the manifest totals.
# See README.md and scripts/verify_samples.py.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="hf_openhrf_ulmshare_mouse_brain_iq_i16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"
command -v zstd >/dev/null || { echo "FATAL: zstd not found" >&2; exit 1; }
[ -s "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" ] || { echo "FATAL: run build.sh first" >&2; exit 1; }
python3 "$RECIPE_DIR/scripts/selftest.py" > /dev/null
python3 "$RECIPE_DIR/scripts/verify_samples.py" "$RECIPE_DIR" "$DATA_ROOT"
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
