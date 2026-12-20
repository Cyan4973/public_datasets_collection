#!/usr/bin/env bash
# Build S-BIAD3605 final-iteration MINFLUX dcr samples (float64 LE) from the
# locally fetched MAT v5 byte ranges only.
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="bia_sbiad3605_minflux_npc_detector_channel_ratio_f64"
SERIES_ID="minflux_npc_final_iteration_dcr_f64"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SAMPLES="$DATA_ROOT/samples/$DATASET_ID"
INDEX="$DATA_ROOT/index/$DATASET_ID/samples.jsonl"
STATS="$DATA_ROOT/filtered/$DATASET_ID/build_stats.json"
SCRATCH="$DATA_ROOT/filtered/$DATASET_ID/selftest"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

n_complete=$(find "$DL/mat" -mindepth 2 -maxdepth 2 -name .complete 2>/dev/null | wc -l)
[ "$n_complete" = 44 ] || { echo "FATAL: $n_complete of 44 files downloaded; run download.sh first" >&2; exit 1; }

# MAT v5 walker self-test on synthetic exports (offline).
rm -rf "$SCRATCH"
python3 -I "$RECIPE_DIR/scripts/selftest.py" "$SCRATCH"
rm -rf "$SCRATCH"

rm -rf "$SAMPLES"
mkdir -p "$SAMPLES"
python3 -I "$RECIPE_DIR/scripts/build_samples.py" "$RECIPE_DIR/scripts/selection.tsv" "$DL" "$SAMPLES" \
  "$INDEX" "$STATS" "$DATASET_ID" "$SERIES_ID" "$DATA_ROOT"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
