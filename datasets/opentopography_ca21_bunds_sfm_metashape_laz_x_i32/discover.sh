#!/usr/bin/env bash
# Documentation of how sources.tsv was resolved (2026-12-23). Not run by
# download.sh. Lists the anonymous OpenTopography MinIO bucket pc-bulk under
# CA21_Bunds/ (ListObjectsV2, one page, IsTruncated=false), keeps the .laz
# tiles of 1-50 MB (scripts/select_tiles.py), fetches a 4 KiB header prefix of
# each with a ranged GET and pins point count, X offset and X bounds
# (scripts/probe_headers.py). Writes to a scratch dir; compare the result with
# the committed sources.tsv before replacing it.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${1:-/tmp/autocollect/opentopography_ca21_bunds_sfm_metashape_laz_x_i32/discover}"
BASE="https://opentopography.s3.sdsc.edu/pc-bulk/CA21_Bunds/"
mkdir -p "$OUT/hdr"
curl -fsS --max-time 120 -o "$OUT/listing.xml" \
  "https://opentopography.s3.sdsc.edu/pc-bulk/?list-type=2&prefix=CA21_Bunds/&max-keys=1000"
python3 -I "$RECIPE_DIR/scripts/select_tiles.py" "$OUT/listing.xml" > "$OUT/selected.tsv"
cut -f1 "$OUT/selected.tsv" | while read -r tile; do
  curl -fsS --max-time 60 -r 0-4095 -o "$OUT/hdr/$tile.head" "$BASE$tile"
done
python3 -I "$RECIPE_DIR/scripts/probe_headers.py" "$OUT/selected.tsv" "$OUT/hdr" "$BASE" > "$OUT/sources.tsv"
diff -q "$OUT/sources.tsv" "$RECIPE_DIR/sources.tsv" && echo "sources.tsv unchanged"
