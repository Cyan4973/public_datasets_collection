#!/usr/bin/env bash
# Documentation of how sources.tsv was resolved (2026-12-16). Not part of the
# download/build path; re-run only to audit drift of the EPA listing.
#
# 1. Scrape every per-station multi-year zip link from the RadNet CSV-downloads
#    page (140 links; 136 under other-files/2026-02, 4 under other-files/2025-02).
# 2. HEAD each link for Content-Length and Last-Modified.
# Output is a candidate TSV on stdout in the sources.tsv column order (sha256
# blank; it is pinned from the first full download, see README).
set -euo pipefail

PAGE_URL="https://www.epa.gov/radnet/radnet-csv-file-downloads"
UA="openzl-public-datasets-radnet/1.0"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

curl -fsSL --max-time 120 --user-agent "$UA" -o "$tmp/page.html" "$PAGE_URL"
grep -oE 'https://www\.epa\.gov/system/files/other-files/[0-9]{4}-[0-9]{2}/[a-z_-]+_[0-9]{4}-[0-9]{4}(_[0-9]+)?\.zip' \
  "$tmp/page.html" | sort -u > "$tmp/urls.txt"
echo "zip links: $(wc -l < "$tmp/urls.txt")" >&2

printf 'station_key\tfilename\tsize_bytes\tsha256\tlast_modified\turl\n'
while read -r url; do
  fn="${url##*/}"
  key="$(printf '%s' "$fn" | sed -E 's/_[0-9]{4}-[0-9]{4}(_[0-9]+)?\.zip$//' | tr '[:lower:]' '[:upper:]')"
  hdr="$(curl -fsSIL --max-time 60 --user-agent "$UA" "$url" | tr -d '\r')"
  size="$(printf '%s\n' "$hdr" | grep -i '^content-length:' | tail -1 | awk '{print $2}')"
  lm="$(printf '%s\n' "$hdr" | grep -i '^last-modified:' | tail -1 | cut -d' ' -f2-)"
  printf '%s\t%s\t%s\t\t%s\t%s\n' "$key" "$fn" "$size" "$lm" "$url"
done < "$tmp/urls.txt" | sort -t $'\t' -k2,2
