#!/usr/bin/env bash
# Build one raw uint8 sample per OCT B-scan PNG from the local zip only
# (no network access).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mendeley_thorlabs_callisto_textile_oct_bscans_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
ZIP="$DATA_ROOT/downloads/$DATASET_ID/FabricOCTData.zip"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

if [ ! -s "$ZIP" ]; then
  echo "FATAL: missing $ZIP; run download.sh first" >&2
  exit 1
fi

python3 -I "$RECIPE_DIR/scripts/selftest.py"
python3 -I "$RECIPE_DIR/scripts/oct_build.py" "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
