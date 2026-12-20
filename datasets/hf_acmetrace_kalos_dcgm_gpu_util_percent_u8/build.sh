#!/usr/bin/env bash
# Build uint8 GPU-utilization samples (one per contiguous reporting segment of
# one Kalos GPU, >= 1,000 x 15-s values) from the local GPU_UTIL.csv only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_acmetrace_kalos_dcgm_gpu_util_percent_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

SRC="$DOWNLOAD_DIR/GPU_UTIL.csv"
[[ -f "$SRC" ]] || { echo "FATAL: missing $SRC (run download.sh first)" >&2; exit 1; }
[[ "$(stat -c %s "$SRC")" == 843403137 ]] || { echo "FATAL: size mismatch for $SRC" >&2; exit 1; }
printf '%s  %s\n' 995e6a271990e3499afb2c74846e156060bac902e1a618a91b4dd58b96b59b1a "$SRC" \
  | sha256sum --check --status || { echo "FATAL: sha256 mismatch for $SRC" >&2; exit 1; }
echo "inputs ok"

python3 -I "$RECIPE_DIR/scripts/build_gpu_util.py" \
  --dataset-id "$DATASET_ID" \
  --data-root "$DATA_ROOT" \
  --source "$SRC" \
  --expect-columns 2344 \
  --step-seconds 15 \
  --min-segment 1000

echo "[$(date -Is)] build done dataset=$DATASET_ID"
