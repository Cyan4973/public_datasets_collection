#!/usr/bin/env bash
# Independently re-derive every FRP sample from the local zips and check the
# index, sample set, lattice, non-degeneracy, floors and manifest counts.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="nasa_firms_modis_c61_country_fire_radiative_power_f32"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$REPO_ROOT/$DATA_DIR" ;; esac
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_dir=$DATA_DIR"
python3 -I "$RECIPE_DIR/scripts/verify_frp.py" "$RECIPE_DIR" "$DATA_DIR"
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
