#!/usr/bin/env bash
# Local-only build: stream the pinned ENHD CSV row by row and emit the
# totdasqkm and pathlength columns as two separate LE float64 series, one
# sample per NHDPlusV2 Vector Processing Unit (vpuid) in source row order.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="usgs_enhd_nhdplusv2_flowline_drainage_area_pathlength_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

CSV="$DATA_ROOT/downloads/$DATASET_ID/enhd_nhdplusatts.csv"
[[ -f "$CSV" && "$(stat -c %s "$CSV")" == "513270898" ]] || { echo "missing or wrong-size $CSV; run download.sh" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/enhd_build.py" build --repo-root "$REPO_ROOT" --data-dir "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
