#!/usr/bin/env bash
# Resolve and pin every station-year IIWG file of the NOAA NCEI Ionospheric
# Digital Database (1957-1990) into sources.tsv. Metadata only: the 34
# year-directory listings plus, per listed .iwg file, one 512-byte head range
# GET (station header line and first data-header line, Content-Range total
# size, Last-Modified). No full files are fetched.
#
# Columns: year, filename, url, size_bytes, last_modified, station_code,
# station_name, scaling, first_month (year-month of the first data block),
# use ('yes' or the exclusion reason, see select-sources in scripts/iwg.py),
# sha256 ('-' until pinned from the first full download).
#
# Usage: bash discover.sh [OUT_TSV]   (default: sources.tsv next to this file)
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${1:-$RECIPE_DIR/sources.tsv}"
HELPER="$RECIPE_DIR/scripts/iwg.py"
BASE="https://data.ngdc.noaa.gov/instruments/remote-sensing/active/profilers-sounders/ionosonde/Ionospheric%20Digital%20Database/data"
UA="openzl-public-datasets-ncei-idd/1.0"
JOBS="${JOBS:-8}"
TMP="$(mktemp -d /tmp/ncei_idd_discover.XXXXXX)"
trap 'rm -rf "$TMP"' EXIT
export UA TMP HELPER

for year in $(seq 1957 1990); do
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 \
    --connect-timeout 30 --max-time 120 --user-agent "$UA" \
    --output "$TMP/listing_$year.html" "$BASE/$year/"
  python3 "$HELPER" parse-listing --html "$TMP/listing_$year.html" --year "$year" \
    | awk -v y="$year" -v b="$BASE" '{print y "\t" $1 "\t" b "/" y "/" $1}' >> "$TMP/names.tsv"
done
echo "listed $(wc -l < "$TMP/names.tsv") files" >&2

probe_one() {
  local year="$1" name="$2" url="$3" key="$1_$2"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 \
    --connect-timeout 30 --max-time 120 --user-agent "$UA" \
    --range 0-511 --dump-header "$TMP/$key.hdr" --output "$TMP/$key.head" "$url"
  python3 "$HELPER" probe --year "$year" --filename "$name" --url "$url" \
    --head "$TMP/$key.head" --headers "$TMP/$key.hdr" > "$TMP/$key.row"
}
export -f probe_one
tr '\t' '\n' < "$TMP/names.tsv" | xargs -n 3 -P "$JOBS" bash -c 'probe_one "$@"' _

printf 'year\tfilename\turl\tsize_bytes\tlast_modified\tstation_code\tstation_name\tscaling\tfirst_month\tsha256\n' > "$OUT.tmp"
while IFS=$'\t' read -r year name url; do
  cat "$TMP/${year}_${name}.row" >> "$OUT.tmp"
done < "$TMP/names.tsv"
python3 "$HELPER" select-sources --inventory "$OUT.tmp" --out "$OUT"
rm -f "$OUT.tmp"
echo "wrote $OUT ($(($(wc -l < "$OUT") - 1)) files)" >&2
