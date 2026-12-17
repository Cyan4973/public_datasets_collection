#!/usr/bin/env bash
# Build row-major little-endian int16 (1/16 degC) thermistor-chain profile
# samples, one per pinned PANGAEA SIMBA buoy dataset, from the downloaded
# textfiles only. Policy and parser: scripts/simba_build.py.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="pangaea_simba_ice_mass_balance_thermistor_temp_i16"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

if [ ! -s "$DATA_ROOT/downloads/$DATASET_ID/sha256.tsv" ]; then
  echo "FATAL: no completed download (downloads/$DATASET_ID/sha256.tsv); run download.sh first" >&2
  exit 1
fi
python3 -I "$RECIPE_DIR/scripts/simba_build.py" selftest
python3 -I "$RECIPE_DIR/scripts/simba_build.py" build "$DATA_ROOT" "$RECIPE_DIR"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
