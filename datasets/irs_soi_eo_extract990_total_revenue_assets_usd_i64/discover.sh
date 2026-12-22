#!/usr/bin/env bash
# Documentation / re-pinning helper (NOT part of download/build). Lists the
# Form 990 extract zips on the IRS SOI landing page (990-EZ / 990-PF excluded),
# HEADs each for Content-Length and Last-Modified, range-fetches the last 64 KiB
# and prints the single member's name, method, CRC-32, uncompressed and
# compressed sizes from the central directory. Output is the resources.tsv
# material (layout = member extension; sha256 is filled after a full download).
# Small metadata requests only.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LANDING_URL="https://www.irs.gov/statistics/soi-tax-stats-annual-extract-of-tax-exempt-organization-financial-data"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

curl -fsSL --max-time 60 -o "$TMP/landing.html" "$LANDING_URL"
grep -oiE 'href="/pub/irs-soi/[0-9]{2}eo(fin)?extract990\.zip"' "$TMP/landing.html" \
  | sed -E 's/^href="(.*)"$/\1/' | sort -u > "$TMP/links.txt"
printf 'year\turl\tsize_bytes\tlast_modified\tmember\tmethod\tmember_crc32\tmember_uncompressed_bytes\tmember_compressed_bytes\n'
while read -r path; do
  url="https://www.irs.gov$path"
  hdr="$(curl -fsSIL --max-time 60 "$url" | tr -d '\r')"
  size="$(printf '%s\n' "$hdr" | awk -F': ' 'tolower($1)=="content-length"{v=$2} END{print v}')"
  lm="$(printf '%s\n' "$hdr" | awk -F': ' 'tolower($1)=="last-modified"{v=$2} END{print v}')"
  curl -fsSL --max-time 60 -r "$((size - 65536))-$((size - 1))" -o "$TMP/tail.bin" "$url"
  name="${path##*/}"
  year="20${name:0:2}"
  python3 -I "$RECIPE_DIR/scripts/eo990.py" cd-entry --tail "$TMP/tail.bin" --size "$size" \
    | while IFS=$'\t' read -r member meth crc us cs; do
        printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$year" "$url" "$size" "$lm" "$member" "$meth" "$crc" "$us" "$cs"
      done
done < "$TMP/links.txt"
