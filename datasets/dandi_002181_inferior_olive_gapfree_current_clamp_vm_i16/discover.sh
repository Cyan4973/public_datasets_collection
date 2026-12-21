#!/usr/bin/env bash
# Resolve selection.tsv / excluded.tsv for DANDI:002181 from small probes only
# (documentation of how the pinned selection was made; download.sh does not run it).
#   1. draft version JSON + full asset listing (3 pages of 1000)
#   2. first 16 KiB of each of the 331 gap-free .abf files (ABF2 header)
#   3. the 47 rawdata_readingnotes.json files
#   4. five 32 KiB data windows (5/25/50/75/95 %) of every header-passing file
#   5. scripts/discover.py select (offline), then the asset records of the
#      selected files for their dandi:sha2-256 digests, then select again.
# Total transfer about 55 MB. Cache: ${DISCOVER_DIR:-/tmp/autocollect/<id>/discover}.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="dandi_002181_inferior_olive_gapfree_current_clamp_vm_i16"
CACHE="${DISCOVER_DIR:-/tmp/autocollect/$DATASET_ID/discover}"
API="https://api.dandiarchive.org/api"
TOOL=(python3 -I "$RECIPE_DIR/scripts/discover.py" --cache "$CACHE" --recipe-dir "$RECIPE_DIR")
mkdir -p "$CACHE/hdr" "$CACHE/win" "$CACHE/notes"

get() { # url out [range]
  [ -s "$2" ] && return 0
  if [ -n "${3:-}" ]; then
    curl -fsSL --retry 5 --retry-delay 3 --max-time 120 -r "$3" -o "$2.part" "$1"
  else
    curl -fsSL --retry 5 --retry-delay 3 --max-time 120 -o "$2.part" "$1"
  fi
  mv "$2.part" "$2"
}

get "$API/dandisets/002181/versions/draft/" "$CACHE/dandiset_version.json"
for p in 1 2 3; do
  get "$API/dandisets/002181/versions/draft/assets/?order=path&page=$p&page_size=1000" "$CACHE/assets_p$p.json"
done
"${TOOL[@]}" list-gapfree | while IFS=$'\t' read -r aid url; do
  get "$url" "$CACHE/hdr/$aid.bin" 0-16383
done
"${TOOL[@]}" list-notes | while IFS=$'\t' read -r name url; do
  get "$url" "$CACHE/notes/$name"
done
"${TOOL[@]}" list-windows | while IFS=$'\t' read -r name st en url; do
  get "$url" "$CACHE/win/$name.bin" "$st-$en"
done
"${TOOL[@]}" select
"${TOOL[@]}" list-assets | while read -r aid; do
  get "$API/assets/$aid/" "$CACHE/asset_$aid.json"
done
"${TOOL[@]}" select --require-asset-meta
