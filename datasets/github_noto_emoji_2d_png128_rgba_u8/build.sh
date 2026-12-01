#!/usr/bin/env bash
# Decode every frozen Noto 2D/png/128 PNG into one raw interleaved RGBA uint8
# 128x128x4 sample, from local files only (no network access).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="github_noto_emoji_2d_png128_rgba_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SCRIPTS="$RECIPE_DIR/scripts"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

for f in README.md 2D_svg_LICENSE png128_census.json; do
  if [ ! -s "$DOWNLOAD_DIR/$f" ]; then
    echo "FATAL: missing $DOWNLOAD_DIR/$f; run download.sh first" >&2
    exit 1
  fi
done

python3 -I -B "$SCRIPTS/selftest.py"
python3 -I -B "$SCRIPTS/noto.py" check-license "$DOWNLOAD_DIR/README.md" "$DOWNLOAD_DIR/2D_svg_LICENSE"
python3 -I -B "$SCRIPTS/noto.py" build "$DATA_ROOT" "$SCRIPTS/files.tsv"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
