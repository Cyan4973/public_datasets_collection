#!/usr/bin/env bash
# Author-time discovery (documentation of how entries.tsv was resolved).
# Not part of the download/build/verify path. Makes one RCSB Search API POST
# plus one small VolumeServer header GET (~1.5 KB) per drawn entry, sequentially.
#   OUT_DIR=/tmp/somewhere bash discover.sh
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT_DIR="${OUT_DIR:-/tmp/autocollect/rcsb_volserver_xray_2fofc_density_u8/discovery}"
SEED="${SEED:-20261216}"
N_DRAW="${N_DRAW:-260}"
N_KEEP="${N_KEEP:-120}"
MAX_VOXELS="${MAX_VOXELS:-4000000}"
UA="openzl-public-datasets-rcsb-volserver/1.0"
mkdir -p "$OUT_DIR/headers"
curl -fsS --max-time 300 -A "$UA" -X POST -H 'Content-Type: application/json' \
  --data @"$RECIPE_DIR/scripts/search_query.json" \
  https://search.rcsb.org/rcsbsearch/v2/query -o "$OUT_DIR/ids.json"
python3 -I "$RECIPE_DIR/scripts/select_entries.py" draw "$OUT_DIR/ids.json" "$SEED" "$N_DRAW" > "$OUT_DIR/drawn.txt"
while read -r pid; do
  f="$OUT_DIR/headers/$pid.json"
  [ -s "$f" ] && continue
  curl -fsS --max-time 60 --retry 3 -A "$UA" "https://maps.rcsb.org/x-ray/$pid/" -o "$f" || echo '{}' > "$f"
  sleep 0.3
done < "$OUT_DIR/drawn.txt"
python3 -I "$RECIPE_DIR/scripts/select_entries.py" filter "$OUT_DIR/headers" "$OUT_DIR/drawn.txt" \
  "$N_KEEP" "$MAX_VOXELS" "$OUT_DIR/entries.tsv"
echo "copy $OUT_DIR/entries.tsv to $RECIPE_DIR/entries.tsv after review"
