#!/usr/bin/env bash
# Build one raw little-endian uint16 sample (128 beams x 1024 columns of
# ambient NIR, stored point order) per pinned CANOE Ouster OS1-128 scan from
# the local .bin files (no network access).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="canoe_ouster_os1_128_ambient_nir_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

for f in DATA_LICENSE.md DATA_REFERENCE.md; do
  if [ ! -s "$DOWNLOAD_DIR/$f" ]; then
    echo "FATAL: missing $DOWNLOAD_DIR/$f; run download.sh first" >&2
    exit 1
  fi
done

python3 -I "$RECIPE_DIR/scripts/selftest.py"
python3 -I "$RECIPE_DIR/scripts/canoe_build.py" build "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
