#!/usr/bin/env bash
# Documentation helper (NOT part of the acceptance path): shows how the per-file
# pins in scripts/resources.tsv were resolved. Fetches every declared FullSize
# disp{1,5}.png and dmin.txt into a scratch directory (default
# /tmp/autocollect/<id>/discover) and prints a TSV of
# set, scene, file, size_bytes, sha256, url.
# Total transfer is ~5 MB.
set -euo pipefail

DATASET_ID="middlebury_stereo_2005_2006_fullsize_gt_disparity_u8"
OUT="${1:-/tmp/autocollect/$DATASET_ID/discover}"
BASE="https://vision.middlebury.edu/stereo/data"
SCENES_2005="Art Books Dolls Laundry Moebius Reindeer"
SCENES_2006="Aloe Baby1 Baby2 Baby3 Bowling1 Bowling2 Cloth1 Cloth2 Cloth3 Cloth4 Flowerpots Lampshade1 Lampshade2 Midd1 Midd2 Monopoly Plastic Rocks1 Rocks2 Wood1 Wood2"
mkdir -p "$OUT"

printf 'set\tscene\tfile\tsize_bytes\tsha256\turl\n'
for set in 2005 2006; do
  if [ "$set" = 2005 ]; then scenes="$SCENES_2005"; else scenes="$SCENES_2006"; fi
  for scene in $scenes; do
    for file in disp1.png disp5.png dmin.txt; do
      url="$BASE/scenes$set/FullSize/$scene/$file"
      dest="$OUT/$set/$scene/$file"
      mkdir -p "$(dirname "$dest")"
      [ -s "$dest" ] || curl -fsSL --retry 5 --retry-delay 2 --max-time 120 -o "$dest" "$url"
      size="$(wc -c < "$dest" | tr -d ' ')"
      sha="$(sha256sum "$dest" | cut -d' ' -f1)"
      printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$set" "$scene" "$file" "$size" "$sha" "$url"
    done
  done
done
