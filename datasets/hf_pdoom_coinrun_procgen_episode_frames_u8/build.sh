#!/usr/bin/env bash
# Decode the two pinned CoinRun test shards (local files only) into one raw
# uint8 [T,64,64,3] sample per ArrayRecord record.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_pdoom_coinrun_procgen_episode_frames_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

command -v zstd >/dev/null || { echo "FATAL: zstd CLI is required" >&2; exit 1; }
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
for f in test_data_0000.array_record test_data_0001.array_record metadata.json; do
  [ -s "$DOWNLOAD_DIR/$f" ] || { echo "FATAL: missing $DOWNLOAD_DIR/$f (run download.sh)" >&2; exit 1; }
done

python3 -I "$RECIPE_DIR/scripts/coinrun_ar.py" selftest
python3 -I "$RECIPE_DIR/scripts/coinrun_ar.py" build \
  --downloads "$DOWNLOAD_DIR" \
  --data-root "$DATA_ROOT" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/build_stats.json"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
