#!/usr/bin/env bash
# Independently re-derive every sample from the downloaded members and check
# bytes, index rows, packet coverage, the <=255 code range and manifest totals.
set -euo pipefail

DATASET_ID="nyu_dublin2015_riegl_fwf_lidar_waveform_u8"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
[[ "$DATA_DIR" = /* ]] || DATA_DIR="$REPO_ROOT/$DATA_DIR"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1

echo "[$(date -Is)] verify start dataset=$DATASET_ID data_dir=$DATA_DIR"
python3 -I "$RECIPE_DIR/scripts/verify_fwf.py" "$DATA_DIR" "$RECIPE_DIR"
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
