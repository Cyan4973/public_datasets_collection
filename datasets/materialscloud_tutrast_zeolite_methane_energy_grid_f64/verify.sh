#!/usr/bin/env bash
# Independently re-derive and check the TuTraSt methane energy-grid samples.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="materialscloud_tutrast_zeolite_methane_energy_grid_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
ZIP="$DATA_ROOT/downloads/$DATASET_ID/TuTraST_zeolite_methane.zip"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

[ "$(md5sum "$ZIP" | cut -d' ' -f1)" = "d63ad75faf11376781bcdc3468b924b9" ] || {
  echo "FATAL: zip MD5 mismatch" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/tutrast_cube.py" selftest
python3 -I "$RECIPE_DIR/scripts/tutrast_cube.py" verify \
  --zip "$ZIP" \
  --data-root "$DATA_ROOT" \
  --samples-dir "$DATA_ROOT/samples/$DATASET_ID" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
