#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="bossdb_kuan2020_xnh_drosophila_brain_120nm_slices_u8"
DL="$DATA_ROOT/downloads/$DATASET_ID"
CHUNK_DIR="$DL/120.0_120.0_120.0"
TABLE="$RECIPE_DIR/scripts/chunks.tsv"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

[ -s "$DL/info.json" ] || { echo "FATAL: missing $DL/info.json; run download.sh first" >&2; exit 1; }
nchunks="$(find "$CHUNK_DIR" -maxdepth 1 \( -name '*.gz' -o -name '*.raw' \) | wc -l | tr -d ' ')"
[ "$nchunks" = "980" ] || { echo "FATAL: expected 980 chunk files in $CHUNK_DIR, found $nchunks" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/xnh_slices.py" selftest --workdir "$DATA_ROOT/filtered/$DATASET_ID/selftest"

python3 -I "$RECIPE_DIR/scripts/xnh_slices.py" build \
  --table "$TABLE" \
  --chunk-dir "$CHUNK_DIR" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/build_stats.json" \
  --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
