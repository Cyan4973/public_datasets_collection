#!/usr/bin/env bash
# Documentation of how sources.tsv / excluded.tsv were resolved (2026-12-24).
# Not run by download.sh. Lists the anonymous OpenTopography pc-bulk bucket
# (ListObjectsV2, prefixes CA21_Salt/ and CA21_Ferrum/, one page each,
# IsTruncated=false), pins every .laz key's size with HEAD, fetches a 4 KiB
# header range and the chunk-table tail range of every tile, and pins the
# per-tile facts (scripts/resolve_sources.py). About 1 MB of transfer.
# Writes to a scratch dir; compare with the committed files before replacing.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
OUT="${1:-/tmp/autocollect/opentopography_ca21_saltferrum_sfm_point_normal_i8/discover}"
BASE="https://opentopography.s3.sdsc.edu/pc-bulk/"
mkdir -p "$OUT/hdr" "$OUT/tail"
for p in CA21_Salt CA21_Ferrum; do
  curl -fsS --max-time 120 -o "$OUT/$p.xml" \
    "https://opentopography.s3.sdsc.edu/pc-bulk/?list-type=2&prefix=$p/&max-keys=1000"
done
python3 -I "$RECIPE_DIR/scripts/resolve_sources.py" list "$OUT/CA21_Salt.xml" "$OUT/CA21_Ferrum.xml" \
  > "$OUT/tiles.tsv"
: > "$OUT/head_sizes.tsv"
while IFS=$'\t' read -r tile key size _lm; do
  len="$(curl -fsSI --max-time 60 "$BASE$key" | tr -d '\r' | awk -F': ' 'tolower($1)=="content-length"{print $2}' | tail -1)"
  printf '%s\t%s\n' "$tile" "$len" >> "$OUT/head_sizes.tsv"
  [[ -s "$OUT/hdr/$tile.head" ]] || curl -fsS --max-time 60 -r 0-4095 -o "$OUT/hdr/$tile.head" "$BASE$key"
  # chunk table pointer = int64 at offset_to_point_data (u32 at header byte 96)
  tp="$(python3 -I -c 'import struct,sys; h=open(sys.argv[1],"rb").read(); o=struct.unpack_from("<I",h,96)[0]; print(struct.unpack_from("<q",h,o)[0])' "$OUT/hdr/$tile.head")"
  [[ -s "$OUT/tail/$tile.tail" ]] || curl -fsS --max-time 60 -r "$tp-$((size - 1))" -o "$OUT/tail/$tile.tail" "$BASE$key"
done < "$OUT/tiles.tsv"
python3 -I "$RECIPE_DIR/scripts/resolve_sources.py" pin "$OUT/tiles.tsv" "$OUT/hdr" "$OUT/tail" \
  "$OUT/head_sizes.tsv" "$REPO_ROOT/tools/laz" "$OUT"
for f in sources.tsv excluded.tsv; do
  diff -q "$OUT/$f" "$RECIPE_DIR/$f" && echo "$f unchanged"
done
