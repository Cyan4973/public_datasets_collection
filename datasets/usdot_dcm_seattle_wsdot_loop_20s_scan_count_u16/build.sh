#!/usr/bin/env bash
# Build WSDOT I-5 mainline loop-day scan-count samples (uint16 LE) from the
# local downloads only. Daily members are ZIP method 9 (Deflate64) and are
# streamed with Info-ZIP `unzip -p` (requires USE_DEFLATE64).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="usdot_dcm_seattle_wsdot_loop_20s_scan_count_u16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1
mkdir -p "$LOG_DIR" "$DATA_ROOT/filtered/$DATASET_ID"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

if ! command -v unzip >/dev/null || ! unzip -v | grep -q USE_DEFLATE64; then
  echo "FATAL: Info-ZIP unzip built with USE_DEFLATE64 is required (members are ZIP method 9, Deflate64)" >&2
  exit 1
fi
python3 -B -I "$RECIPE_DIR/scripts/selftest.py" "$DATA_ROOT/filtered/$DATASET_ID/selftest"
python3 -B -I "$RECIPE_DIR/scripts/build.py" "$DATA_ROOT"
echo "[$(date -Is)] build done"
