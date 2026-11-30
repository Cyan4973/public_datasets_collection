#!/usr/bin/env bash
# Build one raw uint8 1376x1032 sample per BBBC030 DIC image from the local
# images.zip (no network access).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="bbbc030_cho_dic_images_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

for f in BBBC030.html images.zip; do
  if [ ! -s "$DOWNLOAD_DIR/$f" ]; then
    echo "FATAL: missing $DOWNLOAD_DIR/$f; run download.sh first" >&2
    exit 1
  fi
done

python3 -I "$RECIPE_DIR/scripts/selftest.py"
python3 -I "$RECIPE_DIR/scripts/bbbc030.py" check-license "$DOWNLOAD_DIR/BBBC030.html"
python3 -I "$RECIPE_DIR/scripts/bbbc030.py" build "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
