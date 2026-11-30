#!/usr/bin/env bash
# Build 40 raw little-endian uint16 3072x3072 diffraction frames from the
# locally downloaded IRRMC/CSGID tarball prefixes. Local files only.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="irrmc_aps19id_adsc_q315_diffraction_frames_u16"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

if [[ ! -d "$DOWNLOAD_DIR" ]]; then
  echo "ERROR: $DOWNLOAD_DIR missing; run download.sh first" >&2
  exit 1
fi
python3 "$RECIPE_DIR/scripts/irrmc_smv.py" check-license "$DOWNLOAD_DIR/irrmc_home.html"
python3 "$RECIPE_DIR/scripts/irrmc_smv.py" build --download-dir "$DOWNLOAD_DIR" --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
