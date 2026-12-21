#!/usr/bin/env bash
# Documentation of how inventory.tsv and sources.tsv were resolved (not part of
# the acquisition path). Fetches the CMGDS directory listing of 2000_005_FA and
# a 3,840-byte range of each of its 152 SEG-Y files (about 0.6 MB in total),
# writes inventory.tsv, and re-derives sources.tsv with the selection rule.
# Output goes to $1 (default /tmp/usgs_cmgds_2000005fa_discover); the
# committed inventory.tsv / sources.tsv are not overwritten.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${1:-/tmp/usgs_cmgds_2000005fa_discover}"
BASE_URL="https://cmgds.marine.usgs.gov/data/2000_005_FA"
mkdir -p "$OUT/probe"

curl -fsS --max-time 60 -o "$OUT/probe/listing.html" "$BASE_URL/"
for name in $(grep -o 'href="2000_005_FA-l[0-9]*f[0-9]*\.segy"' "$OUT/probe/listing.html" | cut -d'"' -f2 | sort -u); do
  curl -fsS --max-time 60 --range 0-3839 -D "$OUT/probe/$name.hdr" -o "$OUT/probe/$name.bin" "$BASE_URL/$name"
done
python3 "$RECIPE_DIR/scripts/inventory.py" "$OUT/probe" > "$OUT/inventory.tsv"
python3 "$RECIPE_DIR/scripts/select_lines.py" "$OUT/inventory.tsv" > "$OUT/sources.tsv"
diff <(cut -f1-9 "$OUT/sources.tsv") <(cut -f1-9 "$RECIPE_DIR/sources.tsv") && echo "selection reproduces sources.tsv"
