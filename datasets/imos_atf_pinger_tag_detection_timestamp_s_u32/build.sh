#!/usr/bin/env bash
# Build one little-endian uint32 sample (UTC Unix seconds of the kept
# detections, stored order) per picked PINGER-only tag deployment, from the
# local TagMetadata and detection CSVs (no network). Runs the synthetic
# self-test first.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="imos_atf_pinger_tag_detection_timestamp_s_u32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/imos_pinger.py" selftest
python3 -I "$RECIPE_DIR/scripts/imos_pinger.py" build --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
