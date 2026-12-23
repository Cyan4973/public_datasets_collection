#!/usr/bin/env bash
# Build uint32 frame-buffer-used (MiB) samples (one per contiguous reporting
# segment of one Kalos GPU, >= 1,000 x 15-s values) from the local FB_USED.csv only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_acmetrace_kalos_dcgm_fb_used_mib_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

SRC="$DOWNLOAD_DIR/FB_USED.csv"
[[ -f "$SRC" ]] || { echo "FATAL: missing $SRC (run download.sh first)" >&2; exit 1; }
[[ "$(stat -c %s "$SRC")" == 1150709917 ]] || { echo "FATAL: size mismatch for $SRC" >&2; exit 1; }
printf '%s  %s\n' 59d90dc68a17eab03cba32453d26959b209c88ef394642c555200c5d8f26de3b "$SRC" \
  | sha256sum --check --status || { echo "FATAL: sha256 mismatch for $SRC" >&2; exit 1; }
echo "inputs ok"

python3 -I "$RECIPE_DIR/scripts/build_fb_used.py" \
  --dataset-id "$DATASET_ID" \
  --data-root "$DATA_ROOT" \
  --source "$SRC" \
  --expect-columns 2344 \
  --step-seconds 15 \
  --min-segment 1000 \
  --idle-max-mib 16 \
  --max-mib 81920

echo "[$(date -Is)] build done dataset=$DATASET_ID"
