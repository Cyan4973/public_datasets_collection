#!/usr/bin/env bash
# Local-only build: decode the 24 pinned LAZ tiles with tools/laz/laszip.py and
# emit one raw uint8 array of User Data (echo pulse width) bytes per tile, for
# every non-synthetic record in file order.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="geobasis_nrw_3dm_als_fullwave_echo_pulse_width_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/nrw_tiles.py" self-test
python3 -I "$RECIPE_DIR/scripts/build_pulse_width.py" --self-test
python3 -I "$RECIPE_DIR/scripts/nrw_tiles.py" check-all --sources "$RECIPE_DIR/sources.tsv" \
  --download-dir "$DATA_ROOT/downloads/$DATASET_ID" | tail -n 1
python3 -I "$RECIPE_DIR/scripts/build_pulse_width.py" \
  --sources "$RECIPE_DIR/sources.tsv" \
  --data-root "$DATA_ROOT" \
  --laz-dir "$REPO_ROOT/tools/laz" \
  --jobs "${JOBS:-0}"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
