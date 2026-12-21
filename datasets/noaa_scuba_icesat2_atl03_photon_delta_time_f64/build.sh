#!/usr/bin/env bash
# Local-only build: inflate each pinned .las member span, check CRC32 and the
# LAS 1.4 / PDRF 6 / 50-byte layout, and copy record bytes 22..29 (GPS time =
# ATL03 photon delta_time) of every point, in file order, into one raw
# little-endian float64 sample per granule-beam LAS file.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="noaa_scuba_icesat2_atl03_photon_delta_time_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"
python3 -I "$RECIPE_DIR/scripts/scuba.py" build \
  --download-dir "$DATA_ROOT/downloads/$DATASET_ID" --sources "$RECIPE_DIR/sources.tsv" \
  --data-root "$DATA_ROOT" --recipe-dir "$RECIPE_DIR"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
