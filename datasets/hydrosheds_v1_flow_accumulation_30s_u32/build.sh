#!/usr/bin/env bash
# Build: local files only. Runs the decoder self-test, then decodes the six
# pinned local ACC GeoTIFFs and writes one raw little-endian uint32 sample per
# continental region (valid cells in row-major order, nodata 4294967295
# dropped), the sample index, and ingest statistics (scripts/hydroacc.py).
# Parallelism: HYDROACC_WORKERS (default min(24, nproc)).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hydrosheds_v1_flow_accumulation_30s_u32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/hydroacc.py" selftest
python3 -I "$RECIPE_DIR/scripts/hydroacc.py" build --data-dir "$DATA_ROOT" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
