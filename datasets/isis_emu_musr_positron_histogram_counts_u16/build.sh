#!/usr/bin/env bash
# Build raw little-endian uint16 positron-count samples (one per admissible EMU
# run, up to 2 per investigation) from the locally downloaded muon NeXus v2
# files. Local files only.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="isis_emu_musr_positron_histogram_counts_u16"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY="$RECIPE_DIR/scripts/emu.py"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

if [[ ! -d "$DOWNLOAD_DIR/runs" ]]; then
  echo "ERROR: $DOWNLOAD_DIR/runs missing; run download.sh first" >&2
  exit 1
fi
python3 -I -B "$PY" selftest
python3 -I -B "$PY" check-license "$DOWNLOAD_DIR/isis_data_policy.html"
python3 -I -B "$PY" build --download-dir "$DOWNLOAD_DIR" --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
