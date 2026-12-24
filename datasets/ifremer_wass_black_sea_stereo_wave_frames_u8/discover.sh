#!/usr/bin/env bash
# Author-time discovery (NOT part of the download/build path): documents how
# frames.tsv was resolved. Fetches the 7 Black Sea record "input/" Apache
# listings (4-9 MB each), selects left-camera frames k*floor(N/16), k=0..15,
# by position in the sorted list of NNNNNN_01.tif names, then HEADs each
# selected frame to pin its Content-Length, ETag and Last-Modified.
# Usage: bash discover.sh [WORK_DIR]   (default /tmp/autocollect/<id>/discover)
# Writes frames.tsv next to this script.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="ifremer_wass_black_sea_stereo_wave_frames_u8"
WORK="${1:-/tmp/autocollect/$DATASET_ID/discover}"
BASE="https://data-dataref.ifremer.fr/stereo"
RECORDS=(
  BS_2011/2011-10-01_16-18-00_15Hz
  BS_2011/2011-10-04_11-38-00_12Hz
  BS_2011/2011-10-04_13-07-00_12Hz
  BS_2011/2011-10-04_15-30-00_12Hz
  BS_2013/2013-09-22_13-00-01_10Hz
  BS_2013/2013-09-25_12-15-01_12Hz
  BS_2013/2013-09-30_10-20-01_12Hz
)
mkdir -p "$WORK/listings" "$WORK/heads"
for rec in "${RECORDS[@]}"; do
  out="$WORK/listings/$(echo "$rec" | tr / _).html"
  [ -s "$out" ] || curl -fsS --retry 5 --max-time 600 "$BASE/$rec/input/" -o "$out"
done
python3 -I "$RECIPE_DIR/scripts/discover_select.py" select --listings "$WORK/listings" \
  --per-record 16 --out "$WORK/selection.tsv" "${RECORDS[@]}"
while IFS=$'\t' read -r campaign record n_left step k frame url; do
  [ "$campaign" != "campaign" ] || continue
  h="$WORK/heads/${record}_${frame}.hdr"
  [ -s "$h" ] || curl -fsS -I --retry 5 --max-time 60 "$url" -o "$h"
done < "$WORK/selection.tsv"
python3 -I "$RECIPE_DIR/scripts/discover_select.py" pin --selection "$WORK/selection.tsv" \
  --heads "$WORK/heads" --out "$RECIPE_DIR/frames.tsv"
echo "wrote $RECIPE_DIR/frames.tsv"
