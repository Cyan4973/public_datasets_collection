#!/usr/bin/env bash
# Decode dose_rate from the locally downloaded REACH L1C prefixes and emit one
# raw little-endian float64 sample per sensor x dosimeter slot x UTC day,
# grouped into one series per dosimeter flavor letter. Local files only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="cdaweb_reach_iridium_dosimeter_dose_rate_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

export PYTHONDONTWRITEBYTECODE=1
SOURCES_SHA256="9df78f96a9ba0d48b116f492e38de600a4f858c9945c8e1670a41e7096f28eda"
[ "$(sha256sum "$RECIPE_DIR/sources.tsv" | cut -d' ' -f1)" = "$SOURCES_SHA256" ] \
  || { echo "ERROR: sources.tsv does not match its pinned SHA-256" >&2; exit 1; }
python3 -I "$RECIPE_DIR/scripts/selftest.py" > "$LOG_DIR/selftest.build.log"
tail -1 "$LOG_DIR/selftest.build.log"
python3 -I "$RECIPE_DIR/scripts/reach.py" build --recipe-dir "$RECIPE_DIR" --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
