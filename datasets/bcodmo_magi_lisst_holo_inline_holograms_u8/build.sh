#!/usr/bin/env bash
# Build raw uint8 hologram samples from the locally cached RAW.zip member spans.
# Local files only: re-validates the pinned central directory, re-derives the
# per-slot selection (every 40th canonical member, degenerate frames replaced
# by the next member of the same window), inflates each member with CRC-32
# check, strips the 17-byte PGM header and the 2,048-byte instrument trailer
# and writes the 1600x1200 pixel block verbatim.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="bcodmo_magi_lisst_holo_inline_holograms_u8"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SAMPLES="$DATA_ROOT/samples/$DATASET_ID/lisst_holo_hologram_u8"
INDEX_DIR="$DATA_ROOT/index/$DATASET_ID"
FILTERED="$DATA_ROOT/filtered/$DATASET_ID"

mkdir -p "$LOG_DIR" "$SAMPLES" "$INDEX_DIR" "$FILTERED"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

for f in "$DL/cd.bin" "$DL/dataset_718403.md"; do
  [ -s "$f" ] || { echo "FATAL: missing $f; run download.sh first" >&2; exit 1; }
done

python3 -I "$RECIPE_DIR/scripts/holo_tool.py" check-page --page "$DL/dataset_718403.md"
python3 -I "$RECIPE_DIR/scripts/holo_tool.py" build \
  --cd "$DL/cd.bin" --members "$DL/members" --samples "$SAMPLES" \
  --index "$INDEX_DIR/samples.jsonl" --stats "$FILTERED/selection.tsv" --data-root "$DATA_ROOT"

echo "samples=$(find "$SAMPLES" -name '*.bin' | wc -l) bytes=$(find "$SAMPLES" -name '*.bin' -printf '%s\n' | awk '{t+=$1} END {print t+0}')"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
