#!/usr/bin/env bash
# Local-only build: validate labels + IMG checksums, emit each LDEC map as one
# raw row-major uint8 sample, write the sample index and ingest stats.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="nasa_pds_lro_lola_gdr_polar_shot_count_u8"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$REPO_ROOT/$DATA_DIR" ;; esac
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1

echo "[$(date -Is)] build start dataset=$DATASET_ID"
python3 -I "$RECIPE_DIR/scripts/ldec.py" selftest
python3 -I "$RECIPE_DIR/scripts/ldec.py" build --data-dir "$DATA_DIR"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
