#!/usr/bin/env bash
# Build raw little-endian float64 samples (one per day and series) from the
# locally downloaded SOFIE Level-2 v1.3 daily files. Local files only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_aim_sofie_l2_mesospheric_temperature_ice_extinction_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES_SHA256="f1245ee95baac7e1a638b29a75734b0e595360b8fe1610d31c6f80284cca0ad5"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"
export PYTHONDONTWRITEBYTECODE=1

[ "$(sha256sum "$RECIPE_DIR/sources.tsv" | cut -d' ' -f1)" = "$SOURCES_SHA256" ] \
  || { echo "ERROR: sources.tsv does not match the pinned SHA-256" >&2; exit 1; }
python3 -I "$RECIPE_DIR/scripts/selftest.py"

rm -rf "$DATA_ROOT/samples/$DATASET_ID" "$DATA_ROOT/index/$DATASET_ID" "$DATA_ROOT/filtered/$DATASET_ID"
python3 -I "$RECIPE_DIR/scripts/sofie.py" build --recipe-dir "$RECIPE_DIR" --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
