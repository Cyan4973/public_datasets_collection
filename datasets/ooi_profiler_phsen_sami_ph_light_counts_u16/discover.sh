#!/usr/bin/env bash
# Documents how sources.tsv was resolved (run 2026-11-30/12-01). Metadata only:
# fetches the year and month directory listings of the six PHSEN-A
# instruments, selects daily files (scripts/select_files.py) and HEADs each
# selected file for its exact size, ETag and Last-Modified. No payloads.
# Usage: bash discover.sh > sources.tsv
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BASE="https://rawdata.oceanobservatories.org/files"
UA="openzl-public-datasets-ooi-phsen-discover/1.0"
ROOTS=(CE04OSPS/SF01B/PHSENA108 RS01SBPS/SF01A/PHSENA101 RS03AXPS/SF03A/PHSENA301
       CE04OSPS/PC01B/PHSENA106 RS01SBPS/PC01A/PHSENA102 RS03AXPS/PC03A/PHSENA302)
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
mkdir -p "$TMP/months" "$TMP/hdr"

for root in "${ROOTS[@]}"; do
  years="$(curl --silent --show-error --fail --max-time 60 --retry 3 --user-agent "$UA" "$BASE/$root/" \
    | grep -o 'href="20[0-9][0-9]/"' | sed 's/href="//; s/\/"//')"
  for y in $years; do
    months="$(curl --silent --show-error --fail --max-time 60 --retry 3 --user-agent "$UA" "$BASE/$root/$y/" \
      | grep -o 'href="[01][0-9]/"' | sed 's/href="//; s/\/"//')"
    for m in $months; do
      printf 'url = "%s/%s/%s/%s/"\noutput = "%s/months/%s_%s_%s.html"\n' \
        "$BASE" "$root" "$y" "$m" "$TMP" "$(tr / _ <<<"$root")" "$y" "$m"
    done
  done
done > "$TMP/months.cfg"
curl --silent --show-error --fail --parallel --parallel-max 6 --max-time 60 --retry 3 \
  --user-agent "$UA" -K "$TMP/months.cfg"
echo "month listings: $(ls "$TMP/months" | wc -l)" >&2

python3 -I "$RECIPE_DIR/scripts/select_files.py" "$TMP/months" > "$TMP/selection.tsv"
echo "selected files: $(wc -l < "$TMP/selection.tsv")" >&2

while IFS=$'\t' read -r inst dir name ldate lsize; do
  printf 'url = "%s/%s/%s"\noutput = "%s/hdr/%s.hdr"\n' "$BASE" "$dir" "$name" "$TMP" "$name"
done < "$TMP/selection.tsv" > "$TMP/head.cfg"
curl --silent --show-error --fail --head --parallel --parallel-max 8 --max-time 60 --retry 5 \
  --retry-delay 5 --user-agent "$UA" -K "$TMP/head.cfg"

printf 'instrument\tfilename\tsize_bytes\tetag\tlast_modified\turl\n'
while IFS=$'\t' read -r inst dir name ldate lsize; do
  h="$TMP/hdr/$name.hdr"
  [[ -s "$h" ]] || { echo "missing HEAD for $name" >&2; exit 1; }
  # The proxy prepends a "200 Connection established" block; keep the last response.
  size="$(tr -d '\r' < "$h" | awk -F': ' 'tolower($1)=="content-length"{v=$2} END{print v}')"
  etag="$(tr -d '\r' < "$h" | awk -F': ' 'tolower($1)=="etag"{gsub(/"/,"",$2); v=$2} END{print v}')"
  lm="$(tr -d '\r' < "$h" | awk -F': ' 'tolower($1)=="last-modified"{v=$2} END{print v}')"
  [[ -n "$size" && -n "$etag" ]] || { echo "incomplete HEAD for $name" >&2; exit 1; }
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$inst" "$name" "$size" "$etag" "$lm" "$BASE/$dir/$name"
done < "$TMP/selection.tsv"
