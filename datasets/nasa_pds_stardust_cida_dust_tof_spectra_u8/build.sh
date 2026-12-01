#!/usr/bin/env bash
# Emit one uint8 sample per (science event, active AD channel type) from the
# local Stardust CIDA volume tarballs (local files only; nothing is extracted).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_pds_stardust_cida_dust_tof_spectra_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"
for f in sdcida_0001.tgz sdcida_0002.tgz cida1_index.tab next_index.tab; do
  [[ -s "$DOWNLOAD_DIR/$f" ]] || { echo "missing $DOWNLOAD_DIR/$f; run download.sh first" >&2; exit 1; }
done
python3 -I "$RECIPE_DIR/scripts/cida.py" selftest
python3 -I "$RECIPE_DIR/scripts/cida.py" build --data-dir "$DATA_ROOT"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
