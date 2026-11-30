#!/usr/bin/env bash
# Build one little-endian int16 sample per TDoA superframe from the local processed.csv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="imec_uwb_tdoa_racks_dw1000_cir_i16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

CSV="$DATA_ROOT/downloads/$DATASET_ID/processed.csv"
[ -f "$CSV" ] || { echo "FATAL: missing $CSV; run download.sh first" >&2; exit 1; }
CSV_SHA256="33b46be3893b81ea555d8c695d4318acd685e6806b00b36ff8385c78677b9293"
actual_sha="$(sha256sum "$CSV" | cut -d' ' -f1)"
[ "$actual_sha" = "$CSV_SHA256" ] || {
  echo "FATAL: processed.csv sha256 $actual_sha != pinned $CSV_SHA256" >&2; exit 1; }
echo "processed.csv sha256 ok ($CSV_SHA256)"

python3 -I "$RECIPE_DIR/scripts/selftest.py" "$(mktemp -d)/selftest"

rm -rf "$DATA_ROOT/samples/$DATASET_ID" "$DATA_ROOT/index/$DATASET_ID" "$DATA_ROOT/filtered/$DATASET_ID"
python3 -I "$RECIPE_DIR/scripts/build_samples.py" "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
