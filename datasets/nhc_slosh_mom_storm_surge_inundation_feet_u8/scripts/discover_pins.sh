#!/usr/bin/env bash
# Discovery aid (not part of download/build/verify): how sources.tsv sizes and
# members.tsv pins were resolved on 2026-12-21. For each kept zip: HEAD for
# Content-Length / Last-Modified, then a 64 KiB tail range GET and a
# central-directory parse (zip_pins.py) for member names, sizes and CRC32.
# SHA-256 was pinned only for the six zips up to 28 MB (fetched in full as
# probes; Southeast Bahamas/Turks and Caicos added 2026-12-21 in repair);
# the three large zips are pinned by size plus every member's CRC32.
# Writes only under ${SCRATCH:-/tmp/autocollect/nhc_slosh_pins}.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SCRATCH="${SCRATCH:-/tmp/autocollect/nhc_slosh_pins}"
BASE="https://www.nhc.noaa.gov/gis/hazardmaps"
mkdir -p "$SCRATCH"
printf 'zip_file\tmember\tsize_bytes\tcrc32\n' > "$SCRATCH/members.tsv"
while IFS=$'\t' read -r zip_file size _rest; do
  [[ "$zip_file" != "zip_file" ]] || continue
  len="$(curl -sSI --max-time 60 "$BASE/$zip_file" | awk 'tolower($1)=="content-length:"{gsub("\r","",$2); print $2}')"
  echo "$zip_file content-length=$len pinned=$size"
  curl -sSf --max-time 120 -r "$((len - 65536))-" -o "$SCRATCH/tail.bin" "$BASE/$zip_file"
  python3 -I "$RECIPE_DIR/scripts/zip_pins.py" "$zip_file" "$SCRATCH/tail.bin" "$len" >> "$SCRATCH/members.tsv"
done < "$RECIPE_DIR/sources.tsv"
diff "$SCRATCH/members.tsv" "$RECIPE_DIR/members.tsv" && echo "members.tsv reproduced"
