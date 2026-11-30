#!/usr/bin/env bash
# Build S-BIAD608 MINFLUX 2-D live-cell localisation samples (x,y float64 LE)
# from the local set zips only. Members are streamed, never extracted.
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="bia_sbiad608_minflux_kinesin_localization_xy_f64"
SERIES_ID="minflux_localization_xy_f64"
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

for z in 06_FullLength.zip 07_K560N_U2OS.zip 08_K560N_neuron.zip 09_K560C_U2OS_8nm_steps.zip; do
  [ -s "$DL/$z" ] || { echo "FATAL: missing $DL/$z; run download.sh first" >&2; exit 1; }
done

# Parser self-test on synthetic 2021/2022-schema structured npy (offline).
rm -rf "$SCRATCH"
python3 -I "$RECIPE_DIR/scripts/selftest.py" "$SCRATCH"
rm -rf "$SCRATCH"

rm -rf "$SAMPLES"
mkdir -p "$SAMPLES"
python3 -I "$RECIPE_DIR/scripts/build_samples.py" "$RECIPE_DIR/scripts/members.tsv" "$DL" "$SAMPLES" \
  "$INDEX" "$STATS" "$DATASET_ID" "$SERIES_ID" "$DATA_ROOT"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
