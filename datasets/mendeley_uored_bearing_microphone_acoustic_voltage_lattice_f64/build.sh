#!/usr/bin/env bash
# Build the bearing-microphone samples (MAT <stem>(:,2), float64 LE) from the locally
# downloaded, publisher-sha256-validated MAT files only.
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mendeley_uored_bearing_microphone_acoustic_voltage_lattice_f64"
SERIES_ID="bearing_microphone_voltage_col2_f64"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SAMPLES="$DATA_ROOT/samples/$DATASET_ID"
INDEX="$DATA_ROOT/index/$DATASET_ID/samples.jsonl"
STATS="$DATA_ROOT/filtered/$DATASET_ID/build_stats.json"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

[ -f "$DL/mat/.complete" ] || { echo "FATAL: $DL/mat incomplete; run download.sh first" >&2; exit 1; }

# zip-suffix / MAT v5 decoder self-test on synthetic input (offline).
python3 -I -B "$RECIPE_DIR/scripts/uored.py" selftest

rm -rf "$SAMPLES" "$(dirname "$INDEX")"
mkdir -p "$SAMPLES"
python3 -I -B "$RECIPE_DIR/scripts/uored.py" build "$DL/mat" "$RECIPE_DIR/scripts/members.tsv" "$SAMPLES" \
  "$INDEX" "$STATS" "$DATASET_ID" "$SERIES_ID" "$DATA_ROOT"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
