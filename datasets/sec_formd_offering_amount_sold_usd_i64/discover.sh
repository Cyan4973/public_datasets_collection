#!/usr/bin/env bash
# Documentation / re-pin helper (not part of the download/build path).
# Resolves every quarterly Form D data set zip linked from the SEC listing
# page (2014q1 .. latest; the legacy 2008q1 and 2012q1 bundles are excluded),
# then, for each zip, records Content-Length and Last-Modified (HEAD) and the
# OFFERING.tsv central-directory entry (member path, CRC-32, uncompressed and
# compressed sizes) from a range-fetched zip tail. Writes resources.tsv to
# stdout-redirectable OUT (default: ./resources.tsv in the current directory).
# Sequential, ~1 request/s, descriptive User-Agent (SEC fair-access policy).
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${OUT:-resources.tsv}"
UA="${SEC_USER_AGENT:-openzl-public-datasets-collection/1.0 (research dataset recipe; contact: openzl-datasets@example.org)}"
LISTING_URL="https://www.sec.gov/data-research/sec-markets-data/form-d-data-sets"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

curl -fsSL --max-time 60 -A "$UA" -o "$TMP/listing.html" "$LISTING_URL"
sleep 1
grep -oE 'href="/files/[^"]*/form-d-data-sets/20[0-9]{2}q[1-4]_d\.zip"' "$TMP/listing.html" \
  | sed -E 's/^href="(.*)"$/\1/' | sort -u -t/ -k6 \
  | grep -vE '/(2008q1|2012q1)_d\.zip$' > "$TMP/links.txt"
echo "quarterly links: $(wc -l < "$TMP/links.txt")" >&2

printf 'label\turl\tsize_bytes\tlast_modified\toffering_member\toffering_crc32\toffering_uncompressed_bytes\toffering_compressed_bytes\n' > "$OUT"
while read -r path; do
  url="https://www.sec.gov$path"
  name="${path##*/}"; label="${name%_d.zip}"
  hdr="$(curl -fsSIL --max-time 30 -A "$UA" "$url" | tr -d '\r')"
  size="$(printf '%s\n' "$hdr" | awk -F': ' 'tolower($1)=="content-length"{v=$2} END{print v}')"
  lm="$(printf '%s\n' "$hdr" | awk -F': ' 'tolower($1)=="last-modified"{v=$2} END{print v}')"
  sleep 1
  start=$(( size > 65536 ? size - 65536 : 0 ))
  curl -fsSL --max-time 60 -A "$UA" -r "$start-$((size - 1))" -o "$TMP/tail.bin" "$url"
  sleep 1
  entry="$(python3 -I "$RECIPE_DIR/scripts/formd_amount.py" cd-entry --tail "$TMP/tail.bin" --zip-size "$size")"
  printf '%s\t%s\t%s\t%s\t%s\n' "$label" "$url" "$size" "$lm" "$entry" >> "$OUT"
  echo "$label $size $entry" >&2
done < "$TMP/links.txt"
