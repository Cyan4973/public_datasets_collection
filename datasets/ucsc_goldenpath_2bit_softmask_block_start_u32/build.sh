#!/usr/bin/env bash
# Build one uint32 maskBlockStarts sample per main chromosome from the local
# .2bit metadata ranges only (no network).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ucsc_goldenpath_2bit_softmask_block_start_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
SAMPLES_DIR="$DATA_ROOT/samples/$DATASET_ID"
INDEX="$DATA_ROOT/index/$DATASET_ID/samples.jsonl"
STATS="$DATA_ROOT/filtered/$DATASET_ID/build_stats.json"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

[ -s "$DOWNLOAD_DIR/validation.json" ] || { echo "FATAL: missing $DOWNLOAD_DIR/validation.json; run download.sh first" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/twobit.py" selftest
# re-run the structural validation on the local ranges before emitting anything
python3 -I "$RECIPE_DIR/scripts/twobit.py" validate --assemblies "$RECIPE_DIR/scripts/assemblies.tsv" \
  --download-dir "$DOWNLOAD_DIR" --out "$DOWNLOAD_DIR/validation.build.json"

rm -rf "$SAMPLES_DIR" "$(dirname "$INDEX")"
mkdir -p "$SAMPLES_DIR" "$(dirname "$INDEX")" "$(dirname "$STATS")"

python3 -I "$RECIPE_DIR/scripts/twobit.py" build \
  --assemblies "$RECIPE_DIR/scripts/assemblies.tsv" \
  --download-dir "$DOWNLOAD_DIR" \
  --samples-dir "$SAMPLES_DIR" \
  --index "$INDEX" \
  --stats "$STATS" \
  --data-root "$DATA_ROOT" \
  --dataset-id "$DATASET_ID"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
