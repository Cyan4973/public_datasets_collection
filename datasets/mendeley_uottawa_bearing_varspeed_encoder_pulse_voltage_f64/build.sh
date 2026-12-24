#!/usr/bin/env bash
# Build the encoder-voltage samples (Channel_2, float64 LE) from the locally
# downloaded, validated zip only. Members are read in place (no extraction).
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mendeley_uottawa_bearing_varspeed_encoder_pulse_voltage_f64"
SERIES_ID="encoder_pulse_voltage_channel2_f64"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SAMPLES="$DATA_ROOT/samples/$DATASET_ID"
INDEX="$DATA_ROOT/index/$DATASET_ID/samples.jsonl"
STATS="$DATA_ROOT/filtered/$DATASET_ID/build_stats.json"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

[ -f "$DL/v43hmbwxpm-2.zip" ] || { echo "FATAL: $DL/v43hmbwxpm-2.zip missing; run download.sh first" >&2; exit 1; }

# MAT v5 / zip decoder self-test on synthetic input (offline).
python3 -I -B "$RECIPE_DIR/scripts/uottawa.py" selftest

rm -rf "$SAMPLES" "$(dirname "$INDEX")"
mkdir -p "$SAMPLES"
python3 -I -B "$RECIPE_DIR/scripts/uottawa.py" build "$DL" "$RECIPE_DIR/scripts/members.tsv" "$SAMPLES" \
  "$INDEX" "$STATS" "$DATASET_ID" "$SERIES_ID" "$DATA_ROOT"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
