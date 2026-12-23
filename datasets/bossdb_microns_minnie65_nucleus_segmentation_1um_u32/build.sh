#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="bossdb_microns_minnie65_nucleus_segmentation_1um_u32"
DL="$DATA_ROOT/downloads/$DATASET_ID"
CHUNK_DIR="$DL/1024_1024_640"
TABLE="$RECIPE_DIR/scripts/chunks.tsv"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

[ -s "$DL/info.json" ] || { echo "FATAL: missing $DL/info.json; run download.sh first" >&2; exit 1; }
nchunks="$(find "$CHUNK_DIR" -maxdepth 1 -name '*.gz' | wc -l | tr -d ' ')"
[ "$nchunks" = "78" ] || { echo "FATAL: expected 78 chunk files in $CHUNK_DIR, found $nchunks" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/microns_nuclei.py" selftest --workdir "$DATA_ROOT/filtered/$DATASET_ID/selftest"

python3 -I "$RECIPE_DIR/scripts/microns_nuclei.py" build \
  --info "$DL/info.json" \
  --chunk-dir "$CHUNK_DIR" \
  --table "$TABLE" \
  --samples-dir "$DATA_ROOT/samples/$DATASET_ID" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/build_stats.json" \
  --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
