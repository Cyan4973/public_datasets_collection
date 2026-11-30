#!/usr/bin/env bash
# Build one little-endian uint64 request-offset sample per virtual disk from the
# locally downloaded trace prefix (local files only).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="alibaba_ebs2020_block_io_offsets_u64"
SERIES_ID="ebs_request_offset_u64"
PREFIX_BYTES=209715200
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

command -v zstd >/dev/null || { echo "FATAL: zstd CLI not found" >&2; exit 1; }
PREFIX="$DATA_ROOT/downloads/$DATASET_ID/alibabaBlock2020.csv.zst.prefix_0_$((PREFIX_BYTES - 1))"
[ -f "$PREFIX" ] || { echo "FATAL: missing $PREFIX; run download.sh first" >&2; exit 1; }
[ "$(stat -c%s "$PREFIX")" = "$PREFIX_BYTES" ] || { echo "FATAL: prefix size mismatch" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/build_ebs.py" \
  --prefix "$PREFIX" \
  --samples-dir "$DATA_ROOT/samples/$DATASET_ID" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --data-root "$DATA_ROOT" \
  --dataset-id "$DATASET_ID" \
  --series-id "$SERIES_ID"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
