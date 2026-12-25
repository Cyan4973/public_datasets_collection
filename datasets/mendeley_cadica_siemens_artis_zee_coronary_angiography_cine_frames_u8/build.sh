#!/usr/bin/env bash
# Build one raw uint8 sample per selected CADICA angiography video (all frames,
# numeric frame order, 512x512 rows top first) from the local Mendeley bulk
# zip. No network access; the inner CADICA.zip is streamed, never extracted.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mendeley_cadica_siemens_artis_zee_coronary_angiography_cine_frames_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

for f in dataset_v5.json files_root_v5.json p9bpx9ctcv-5.zip; do
  if [ ! -s "$DOWNLOAD_DIR/$f" ]; then
    echo "FATAL: missing $DOWNLOAD_DIR/$f; run download.sh first" >&2
    exit 1
  fi
done

CHECK="$RECIPE_DIR/scripts/cadica_download_check.py"
python3 -B "$RECIPE_DIR/scripts/selftest.py"
python3 -I -B "$CHECK" meta "$DOWNLOAD_DIR/dataset_v5.json"
python3 -I -B "$CHECK" files "$DOWNLOAD_DIR/files_root_v5.json"
python3 -I -B "$CHECK" zip "$DOWNLOAD_DIR/p9bpx9ctcv-5.zip" --quick
python3 -B "$RECIPE_DIR/scripts/cadica_build.py" "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
