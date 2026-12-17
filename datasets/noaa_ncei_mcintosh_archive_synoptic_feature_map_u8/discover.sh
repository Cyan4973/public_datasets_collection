#!/usr/bin/env bash
# Resolve and pin the McIntosh Archive classic Level-3 maps used by this recipe.
# Metadata only: one directory listing, then per selected map one HEAD request
# (exact size, Last-Modified) and one 32 KiB range GET (gzip prefix holding the
# primary FITS header: shape, CAR_ROT, DATATYP, MAPPER, MEDIASRC).
# Writes sources.tsv next to this script. Not called by download.sh.
#
# Selection rule: classic suffix-less maps only (ptmc_compo_sm_*_crNNNN_l3.fits.gz,
# CR1487..CR2086; the 'k' Kodaikanal SC19 and 'DO' SC24 maps are excluded by the
# filename regex), every 12th rotation from CR1487: CR1487, 1499, ..., 2075 (50 maps).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HELPER="$RECIPE_DIR/scripts/mcintosh_fits.py"
BASE="https://www.ngdc.noaa.gov/stp/space-weather/solar-data/solar-imagery/composites/synoptic-maps/mc-intosh/ARCHIVE/LEVEL3FITS"
WORK="$(mktemp -d /tmp/mcintosh_discover.XXXXXX)"
trap 'rm -rf "$WORK"' EXIT

curl -fsSL --retry 5 --retry-delay 3 --max-time 120 -o "$WORK/listing.html" "$BASE/"
python3 "$HELPER" select --listing "$WORK/listing.html" --start 1487 --step 12 --count 50 > "$WORK/selected.tsv"

out="$RECIPE_DIR/sources.tsv.tmp"
printf 'cr\tfilename\turl\tsize_bytes\tlast_modified\tnaxis1\tnaxis2\tdatatyp\tmapper\tmediasrc\tsha256\n' > "$out"
while IFS=$'\t' read -r cr filename; do
  url="$BASE/$filename"
  curl -fsSIL --retry 5 --retry-delay 3 --max-time 60 "$url" | tr -d '\r' > "$WORK/head.txt"
  size="$(awk -F': ' 'tolower($1)=="content-length"{v=$2} END{print v}' "$WORK/head.txt")"
  lm="$(awk -F': ' 'tolower($1)=="last-modified"{v=$2} END{print v}' "$WORK/head.txt")"
  curl -fsSL --retry 5 --retry-delay 3 --max-time 60 -r 0-32767 -o "$WORK/prefix.gz" "$url"
  python3 "$HELPER" header --file "$WORK/prefix.gz" > "$WORK/header.json"
  python3 - "$WORK/header.json" "$cr" "$filename" "$url" "$size" "$lm" >> "$out" <<'EOF'
import json, sys
h = json.load(open(sys.argv[1]))
cr, filename, url, size, lm = sys.argv[2:7]
if str(h.get("CAR_ROT", "")).replace(" ", "") != f"CR{cr}":
    sys.exit(f"CAR_ROT {h.get('CAR_ROT')!r} != CR{cr}")
clean = lambda s: str(s).replace("\t", " ")
print("\t".join([cr, filename, url, size, lm, str(h["NAXIS1"]), str(h["NAXIS2"]),
                 clean(h.get("DATATYP", "")), clean(h.get("MAPPER", "")), clean(h.get("MEDIASRC", "")), "-"]))
EOF
  echo "pinned CR$cr size=$size $(tail -n1 "$out" | cut -f6-10)" >&2
  sleep 0.2
done < "$WORK/selected.tsv"
mv "$out" "$RECIPE_DIR/sources.tsv"
echo "wrote $RECIPE_DIR/sources.tsv ($(($(wc -l < "$RECIPE_DIR/sources.tsv") - 1)) maps)" >&2
