#!/usr/bin/env bash
# Decode each pinned session's cached leading ElectricalSeries chunks, clip to 1,250,000 rows (250.0 s at
# 5 kHz) and emit the TA_L and GCN_L electrode columns as separate float64 samples. Local files only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dandi_002010_vanderhorst_mouse_gait_emg_voltage_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

export PYTHONDONTWRITEBYTECODE=1
python3 "$RECIPE_DIR/scripts/selftest.py"
# Re-check the cached license/listing pins and re-derive the layout from cached metadata only (no network).
python3 "$RECIPE_DIR/scripts/emg.py" check-metadata \
  --download-dir "$DATA_ROOT/downloads/$DATASET_ID" --recipe-dir "$RECIPE_DIR"
python3 "$RECIPE_DIR/scripts/emg.py" meta-plan \
  --download-dir "$DATA_ROOT/downloads/$DATASET_ID" --recipe-dir "$RECIPE_DIR" \
  || { echo "ERROR: cached metadata incomplete; rerun download.sh" >&2; exit 1; }
python3 "$RECIPE_DIR/scripts/emg.py" build --data-root "$DATA_ROOT" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
