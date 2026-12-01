#!/usr/bin/env bash
# Build float64 per-segment samples from the local AUDI_A3_3RD_GEN archive.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_comma_steering_control_audi_a3_lateral_dynamics_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
ARCHIVE="$DATA_ROOT/downloads/$DATASET_ID/AUDI_A3_3RD_GEN.zip"
ZIP_BYTES=189985909

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

if [ ! -f "$ARCHIVE" ] || [ "$(stat -c %s "$ARCHIVE")" != "$ZIP_BYTES" ]; then
  echo "FATAL: missing or wrong-sized $ARCHIVE; run download.sh first" >&2
  exit 1
fi

python3 -I "$RECIPE_DIR/scripts/comma_steer_build.py" \
  --archive "$ARCHIVE" \
  --samples-dir "$DATA_ROOT/samples/$DATASET_ID" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --data-root "$DATA_ROOT" \
  --expected-members 3500

echo "[$(date -Is)] build done dataset=$DATASET_ID"
