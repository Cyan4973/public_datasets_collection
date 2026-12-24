#!/usr/bin/env bash
# Documents how scripts/pinned_files_stdmet.tsv was resolved (metadata only,
# no payload downloads).  Not part of the download/build/verify contract.
#
# 1. Fetch the Apache listing of https://www.ndbc.noaa.gov/data/historical/stdmet/
# 2. Keep names matching ^<5-digit id>h(2010..2018)\.txt\.gz$ whose third digit
#    is 0 (NDBC WMO-block numbering 4x0nn / 5x0nn; the xx1nn..xx8nn blocks are
#    CDIP / IOOS partner wave systems, which the probes showed use other period
#    lattices and the build would reject anyway).  Years >= 2019 are never
#    taken (accepted noaa_ndbc_stdmet_historical uses 2019-2023).
# 3. HEAD every kept file for Content-Length and Last-Modified.
# Output: TSV  file  size_bytes  last_modified  sha256('-' unless probed)
set -euo pipefail
OUT="${1:-/tmp/autocollect/noaa_ndbc_stdmet_dominant_wave_period_centisec_u16/pinned_files_stdmet.tsv}"
BASE="https://www.ndbc.noaa.gov/data/historical/stdmet"
TMP="$(mktemp -d)"
curl -fsSL --max-time 300 -o "$TMP/listing.html" "$BASE/"
grep -oE 'href="[0-9]{5}h20(1[0-8])\.txt\.gz"' "$TMP/listing.html" \
  | sed -E 's/^href="//; s/"$//' | grep -E '^[0-9]{2}0' | sort -u > "$TMP/names.txt"
echo "names: $(wc -l < "$TMP/names.txt")" >&2
head_one() {
  local f="$1" h
  h="$(curl -fsSI --max-time 60 --retry 5 --retry-all-errors "$BASE/$f" | tr -d '\r')"
  printf '%s\t%s\t%s\t-\n' "$f" \
    "$(printf '%s\n' "$h" | awk -F': ' 'tolower($1)=="content-length"{print $2}' | tail -1)" \
    "$(printf '%s\n' "$h" | awk -F': ' 'tolower($1)=="last-modified"{print $2}' | tail -1)"
}
export -f head_one; export BASE
xargs -P 8 -I{} bash -c 'head_one {}' < "$TMP/names.txt" | sort > "$TMP/rows.tsv"
{ printf 'file\tsize_bytes\tlast_modified\tsha256\n'; cat "$TMP/rows.tsv"; } > "$OUT"
echo "wrote $OUT rows=$(wc -l < "$TMP/rows.tsv")" >&2
rm -rf "$TMP"
