#!/usr/bin/env bash
# Build one raw uint8 sample (H range samples x 96 beams, R = raw echo plane)
# per selected CFC26 ARIS 1800 frame from local files only (no network).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="caltechdata_cfc26_aris1800_sonar_raw_echo_channel_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

for f in record.json metadata.tar.gz dungeness.tar; do
  if [ ! -s "$DOWNLOAD_DIR/$f" ]; then
    echo "FATAL: missing $DOWNLOAD_DIR/$f; run download.sh first" >&2
    exit 1
  fi
done

python3 -I "$RECIPE_DIR/scripts/selftest.py"
python3 -I "$RECIPE_DIR/scripts/cfc_build.py" check-download "$DATA_ROOT"
python3 -I "$RECIPE_DIR/scripts/cfc_build.py" build "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
