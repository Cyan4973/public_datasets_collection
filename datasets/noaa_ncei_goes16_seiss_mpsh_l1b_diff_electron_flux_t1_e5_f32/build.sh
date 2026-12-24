#!/usr/bin/env bash
# Decode DiffElectronFluxes[:, telescope 0, band 4] (Telescope-1,
# ElectronEnergyBand-5) from the fetched byte ranges of every pinned day and
# emit one raw little-endian float32 sample (86,400 values) per kept UTC day.
# Local files only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="noaa_ncei_goes16_seiss_mpsh_l1b_diff_electron_flux_t1_e5_f32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 "$RECIPE_DIR/scripts/selftest_mpsh_e5.py"
python3 "$RECIPE_DIR/scripts/mpsh_e5.py" build \
  --inventory "$RECIPE_DIR/files.tsv" \
  --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
