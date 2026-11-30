#!/usr/bin/env bash
# Decode FIRST_CH_RCVD_PULSE_ENRGY from the downloaded MOLA AEDR day files and
# emit one raw uint8 sample per UTC-day product. Local files only.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
[[ "$DATA_DIR" = /* ]] || DATA_DIR="$REPO_ROOT/$DATA_DIR"
DATASET_ID="nasa_pds_mgs_mola_aedr_shot_energy_u8"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1

echo "[$(date -Is)] build start dataset=$DATASET_ID"
python3 -I "$RECIPE_DIR/scripts/build_samples.py" "$DATA_DIR" "$RECIPE_DIR"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
