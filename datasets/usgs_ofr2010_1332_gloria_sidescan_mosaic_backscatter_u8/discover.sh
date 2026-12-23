#!/usr/bin/env bash
# Documentation helper (not part of the download/build path): re-derives the
# sheet inventory that scripts/select_sheets.py turned into sheets.tsv.
# Lists the 13 region folders of USGS OFR 2010-1332 gloria_data/, keeps the
# top-level quadrangle zips (composite/ and browse/ subfolders are not
# descended), and HEADs each zip for its exact size, Last-Modified and ETag.
# Usage: bash discover.sh OUT.tsv
set -euo pipefail
out="${1:?usage: discover.sh OUT.tsv}"
base="https://pubs.usgs.gov/of/2010/1332/gloria_data"
regions="aleutian_arc atlantic_coast bering_sea cayman_trough gomex gulf_of_alaska hawaii1 hawaii2 hawaii3 johnston_island kingman_palmyra pacific_coast puerto_rico"
tmp="$(mktemp)"
trap 'rm -f "$tmp"' EXIT
printf 'region\tzip\tsize_bytes\tlast_modified\tetag\n' > "$out"
for region in $regions; do
  curl -fsS --retry 6 --retry-delay 3 --max-time 60 "$base/$region/" -o "$tmp"
  for zip in $(grep -o 'href="[A-Za-z0-9_]*\.zip"' "$tmp" | sed -E 's/href="(.*)"/\1/' | sort -u); do
    hdr="$(curl -fsSI --retry 6 --retry-delay 3 --max-time 60 "$base/$region/$zip" | tr -d '\r')"
    size="$(printf '%s\n' "$hdr" | awk -F': ' 'tolower($1)=="content-length"{print $2}' | tail -1)"
    lm="$(printf '%s\n' "$hdr" | awk -F': ' 'tolower($1)=="last-modified"{print $2}' | tail -1)"
    etag="$(printf '%s\n' "$hdr" | awk -F': ' 'tolower($1)=="etag"{print $2}' | tail -1 | tr -d '"')"
    printf '%s\t%s\t%s\t%s\t%s\n' "$region" "$zip" "$size" "$lm" "$etag" >> "$out"
  done
done
echo "wrote $(($(wc -l < "$out") - 1)) zips to $out"
