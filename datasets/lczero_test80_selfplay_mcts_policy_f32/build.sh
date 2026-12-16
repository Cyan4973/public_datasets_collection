#!/usr/bin/env bash
# Decode the downloaded test80 tar prefixes into one float32 sample per game.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="lczero_test80_selfplay_mcts_policy_f32"
STAMPS=(20240415-1217 20241215-1217 20250801-1217)
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

args=()
for s in "${STAMPS[@]}"; do
  f="$DOWNLOAD_DIR/training-run1-test80-$s.tar.prefix"
  [ -s "$f" ] || { echo "FATAL: missing $f (run download.sh)" >&2; exit 1; }
  args+=(--prefix "$f")
done

python3 -I "$RECIPE_DIR/scripts/lc0_policy.py" selftest --tmp "${TMPDIR:-/tmp}"
python3 -I "$RECIPE_DIR/scripts/lc0_policy.py" build \
  --data-root "$DATA_ROOT" \
  --samples-dir "$DATA_ROOT/samples/$DATASET_ID" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  "${args[@]}"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
