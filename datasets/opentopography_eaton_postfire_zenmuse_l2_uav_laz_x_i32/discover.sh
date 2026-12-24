#!/usr/bin/env bash
# Documentation of how sources.tsv / excluded.tsv were resolved (2026-12-24).
# Not run by download.sh. Lists the anonymous OpenTopography Community
# DataSpace bucket (ListObjectsV2, prefix OTDS.092026.6340.1/, one page,
# IsTruncated=false), dedups the .laz keys by basename, fetches a 4 KiB header
# range and the chunk-table tail range of every unique survey, and pins the
# per-survey facts (scripts/resolve_sources.py). About 0.8 MB of transfer.
# Writes to a scratch dir; compare with the committed files before replacing.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
OUT="${1:-/tmp/autocollect/opentopography_eaton_postfire_zenmuse_l2_uav_laz_x_i32/discover}"
BASE="https://opentopography.s3.sdsc.edu/dataspace/"
mkdir -p "$OUT/hdr" "$OUT/tail"
curl -fsS --max-time 120 -o "$OUT/listing.xml" \
  "https://opentopography.s3.sdsc.edu/dataspace?list-type=2&prefix=OTDS.092026.6340.1/&max-keys=1000"
python3 -I "$RECIPE_DIR/scripts/resolve_sources.py" dedup "$OUT/listing.xml" > "$OUT/unique.tsv"
while IFS=$'\t' read -r survey key size _lm; do
  curl -fsS --max-time 60 -r 0-4095 -o "$OUT/hdr/$survey.head" "$BASE$key"
  # chunk table pointer = int64 at offset_to_point_data (u32 at header byte 96)
  tp="$(python3 -I -c 'import struct,sys; h=open(sys.argv[1],"rb").read(); o=struct.unpack_from("<I",h,96)[0]; print(struct.unpack_from("<q",h,o)[0])' "$OUT/hdr/$survey.head")"
  curl -fsS --max-time 60 -r "$tp-$((size - 1))" -o "$OUT/tail/$survey.tail" "$BASE$key"
done < "$OUT/unique.tsv"
python3 -I "$RECIPE_DIR/scripts/resolve_sources.py" pin "$OUT/unique.tsv" "$OUT/hdr" "$OUT/tail" \
  "$REPO_ROOT/tools/laz" "$OUT"
for f in sources.tsv excluded.tsv; do
  diff -q "$OUT/$f" "$RECIPE_DIR/$f" && echo "$f unchanged"
done
