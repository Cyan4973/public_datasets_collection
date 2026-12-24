#!/usr/bin/env bash
# Emit one little-endian uint32 sample per (measurement-day CSV x TGS 3870-A04
# unit R1..R7) from the local pinned UCI 487 archive. Local files only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="uci_gas_tempmod_figaro_tgs3870_resistance_100ohm_u32"
ZIP="$DATA_ROOT/downloads/$DATASET_ID/gas_sensor_array_temperature_modulation.zip"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

[ -s "$ZIP" ] || { echo "FATAL: missing $ZIP; run download.sh first" >&2; exit 1; }
PINNED_SHA="$(python3 -I -c 'import sys,tomllib;print(tomllib.load(open(sys.argv[1],"rb"))["resources"][0].get("sha256",""))' "$RECIPE_DIR/manifest.toml")"
if [ -n "$PINNED_SHA" ]; then
  printf '%s  %s\n' "$PINNED_SHA" "$ZIP" | sha256sum --check --status || {
    echo "FATAL: $ZIP sha256 does not match manifest pin" >&2; exit 1; }
  echo "archive_sha256_ok=$PINNED_SHA"
else
  echo "WARNING: manifest sha256 not pinned"
fi

python3 -I "$RECIPE_DIR/scripts/tempmod.py" selftest
python3 -I "$RECIPE_DIR/scripts/tempmod.py" build --zip "$ZIP" --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
