#!/usr/bin/env bash
# Build one uint8 logic-word sample per selected sigrok-dumps capture from the
# local pinned tarball only.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="github_sigrok_dumps_logic_analyzer_sample_words_u8"
COMMIT="0ad13477abc959d37fc9a5acbd23901c371c9c76"
TARBALL="$DATA_ROOT/downloads/$DATASET_ID/sigrok-dumps-$COMMIT.tar.gz"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

if [ ! -s "$TARBALL" ]; then
  echo "FATAL: missing $TARBALL; run download.sh first" >&2
  exit 1
fi
python3 -I "$RECIPE_DIR/scripts/srzip.py" selftest
python3 -I "$RECIPE_DIR/scripts/srzip.py" build \
  --tarball "$TARBALL" \
  --sources "$RECIPE_DIR/sources.tsv" \
  --samples-dir "$DATA_ROOT/samples/$DATASET_ID" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
