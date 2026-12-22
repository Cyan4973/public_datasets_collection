#!/usr/bin/env bash
# Optional: re-derive scripts/assets.tsv (how the pinned table was resolved on 2026-12-22).
# Not part of the download contract. Small metadata requests only: 3 API pages (~25 MB JSON),
# an 8 KiB tail range of each eligible 2K-PNG zip (central directory, ~6 MB total) and a
# 1 KiB range at each AmbientOcclusion member's local header (PNG IHDR, ~0.8 MB total).
# Output: $WORK/assets.tsv, diffed against the pin.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ambientcg_procedural_ambient_occlusion_maps_u8"
WORK="${DISCOVER_DIR:-$DATA_ROOT/filtered/$DATASET_ID/discover}"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
TOOL="$RECIPE_DIR/scripts/discover.py"
mkdir -p "$WORK/tails" "$WORK/heads" "$LOG_DIR"
exec > >(tee "$LOG_DIR/discover.latest.log") 2>&1
API="https://ambientcg.com/api/v2/full_json?type=Material&sort=Alphabet&limit=1000&include=mapData,downloadData"

for offset in 0 1000 2000; do
  curl -fsS --retry 5 --max-time 300 -o "$WORK/api_page_$offset.json" "$API&offset=$offset"
done
export WORK
python3 -I "$TOOL" assets --work "$WORK" | xargs -P 8 -n 2 sh -c '
  [ -s "$WORK/tails/$0.tail" ] || curl -fsSL --retry 5 --max-time 120 -r -8192 \
    -o "$WORK/tails/$0.tail" "https://ambientcg.com/get?file=$0_2K-PNG.zip"'
python3 -I "$TOOL" heads --work "$WORK" | xargs -P 8 -n 3 sh -c '
  [ -s "$WORK/heads/$0.head" ] || curl -fsSL --retry 5 --max-time 120 -r "$1-$2" \
    -o "$WORK/heads/$0.head" "https://ambientcg.com/get?file=$0_2K-PNG.zip"'
python3 -I "$TOOL" table --work "$WORK" > "$WORK/assets.tsv"
if cmp -s "$WORK/assets.tsv" "$RECIPE_DIR/scripts/assets.tsv"; then
  echo "discovery reproduces the pinned table"
else
  echo "discovery differs from the pinned table (upstream drift):"
  diff "$RECIPE_DIR/scripts/assets.tsv" "$WORK/assets.tsv" | head -40 || true
fi
