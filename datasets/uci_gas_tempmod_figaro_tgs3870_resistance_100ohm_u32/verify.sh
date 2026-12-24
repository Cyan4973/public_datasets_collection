#!/usr/bin/env bash
# Independently re-derive every sample from the pinned download (csv module +
# Decimal, inner zip read straight from the outer zip) and compare byte-exact.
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
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

[ -s "$ZIP" ] || { echo "FATAL: missing $ZIP" >&2; exit 1; }
python3 -I "$RECIPE_DIR/scripts/verify_tempmod.py" \
  --zip "$ZIP" --data-root "$DATA_ROOT" --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
