#!/usr/bin/env bash
# Documents how sources.tsv was resolved (author phase, 2026-11-30).
# Walks the PSL Apache listings for every station/year/day under
# DisdrometerParsivel/Raw/ and issues one HEAD request per hourly zip to record
# its exact Content-Length and Last-Modified. Not run by download.sh/build.sh.
# The server answers some requests slowly (~10 s); a full walk takes 10-30 min.
# czc/2010 holds bare .txt files (no *_raw.zip) and is therefore not listed.
# The sha256 column of sources.tsv is appended separately (see README).
# Usage: bash discover.sh OUT.tsv
set -euo pipefail
BASE="https://downloads.psl.noaa.gov/psd2/data/realtime/DisdrometerParsivel/Raw"
OUT="${1:?usage: discover.sh OUT.tsv}"
list_dirs() { curl -fsS --max-time 60 "$1" | grep indexcolname | grep -o 'href="[^"/][^"]*/"' | sed 's/href="//;s/"$//' || true; }
list_zips() { curl -fsS --max-time 60 "$1" | grep -o 'href="[a-z]\{3\}[0-9]\{8\}_raw\.zip"' | sed 's/href="//;s/"$//' || true; }
head_one() {
  local url="$1" hdr size lm
  hdr="$(curl -fsSI --max-time 90 --retry 3 "$url" | tr -d '\r')"
  size="$(printf '%s\n' "$hdr" | awk -F': ' 'tolower($1)=="content-length"{print $2}' | tail -1)"
  lm="$(printf '%s\n' "$hdr" | awk -F': ' 'tolower($1)=="last-modified"{print $2}' | tail -1)"
  printf '%s\t%s\t%s\n' "$url" "$size" "$lm"
}
export -f head_one
urls="$(mktemp)"
for st in $(list_dirs "$BASE/"); do
  for yr in $(list_dirs "$BASE/$st"); do
    for doy in $(list_dirs "$BASE/$st$yr"); do
      for f in $(list_zips "$BASE/$st$yr$doy"); do
        echo "$BASE/$st$yr$doy$f" >> "$urls"
      done
    done
  done
done
printf 'station\tyear\tdoy\tfile\turl\tsize_bytes\tlast_modified\n' > "$OUT"
xargs -P 24 -I{} bash -c 'head_one "$@"' _ {} < "$urls" | sort | \
  awk -F'\t' -v OFS='\t' '{n=split($1,p,"/"); print p[n-3], p[n-2], p[n-1], p[n], $1, $2, $3}' >> "$OUT"
rm -f "$urls"
echo "files=$(($(wc -l < "$OUT") - 1))"
