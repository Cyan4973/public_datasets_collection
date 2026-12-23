#!/usr/bin/env bash
# Documentation of how sources.tsv was resolved (run 2026-12-22 by the
# builder; not part of the download/build path).
#
# 1. Fetch the three NCEI NOS coast range listings H04001-H06000,
#    H06001-H08000, H08001-H10000 and take every H<5 digits>/ subdirectory.
# 2. HEAD <range>/<H>/GEODAS/<H>.xyz.gz for every survey (4 concurrent
#    requests, retries). 404 = the survey has no GEODAS xyz file (expected for
#    a large share); 200 = pin Content-Length and Last-Modified.
# 3. Join SURVEY_YEAR from the NCEI NOS hydrographic survey ArcGIS layers
#    (descriptive metadata only, never a selection criterion).
#
# Usage: bash discover.sh <workdir>   (writes <workdir>/sources.tsv and
#        <workdir>/head_status.tsv; copy sources.tsv into the recipe)
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${1:?usage: discover.sh <workdir>}"
BASE="https://data.ngdc.noaa.gov/platforms/ocean/nos/coast"
UA="openzl-public-datasets-nos-hydro-discover/1.0"
mkdir -p "$WORK"

: > "$WORK/surveys.tsv"
for r in H04001-H06000 H06001-H08000 H08001-H10000; do
  curl -fsSL --retry 5 --retry-delay 5 --max-time 300 -A "$UA" -o "$WORK/$r.html" "$BASE/$r/"
  grep -o 'href="H[0-9]\{5\}/"' "$WORK/$r.html" | sed 's/href="\(H[0-9]*\)\/"/\1/' | sort -u \
    | awk -v r="$r" '{print r "\t" $1}' >> "$WORK/surveys.tsv"
done
echo "survey dirs: $(wc -l < "$WORK/surveys.tsv")"

head_one() {  # range survey -> range survey status size last_modified
  local r="$1" s="$2" url hdr st sz lm
  url="$BASE/$r/$s/GEODAS/$s.xyz.gz"
  hdr=$(curl -sS -I -L --retry 5 --retry-delay 3 --max-time 60 -A "$UA" "$url" 2>/dev/null | tr -d '\r') || true
  st=$(printf '%s\n' "$hdr" | awk 'toupper($1) ~ /^HTTP\// {c=$2} END{print c}')
  sz=$(printf '%s\n' "$hdr" | awk 'tolower($1)=="content-length:" {v=$2} END{print v}')
  lm=$(printf '%s\n' "$hdr" | awk 'tolower($1)=="last-modified:" {$1=""; v=substr($0,2)} END{print v}')
  printf '%s\t%s\t%s\t%s\t%s\n' "$r" "$s" "${st:-ERR}" "${sz:-}" "${lm:-}"
}
export -f head_one; export BASE UA
xargs -a "$WORK/surveys.tsv" -P 4 -L 1 bash -c 'head_one $0 $1' > "$WORK/head_status.tsv"
sort -k2,2 -o "$WORK/head_status.tsv" "$WORK/head_status.tsv"
echo "status counts:"; cut -f3 "$WORK/head_status.tsv" | sort | uniq -c

# Survey years (descriptive) from the NCEI ArcGIS NOS hydro layers 1 and 2.
for layer in 1 2; do
  for off in 0 2000 4000 6000; do
    curl -fsSL --retry 5 --max-time 120 -A "$UA" -G \
      "https://gis.ngdc.noaa.gov/arcgis/rest/services/web_mercator/nos_hydro_dynamic/MapServer/$layer/query" \
      --data-urlencode "where=SURVEY_ID >= 'H04001' AND SURVEY_ID <= 'H10000'" \
      --data-urlencode 'outFields=SURVEY_ID,SURVEY_YEAR' --data-urlencode returnGeometry=false \
      --data-urlencode orderByFields=SURVEY_ID --data-urlencode resultOffset=$off \
      --data-urlencode resultRecordCount=2000 --data-urlencode f=json -o "$WORK/arcgis_${layer}_${off}.json"
  done
done
python3 -I "$RECIPE_DIR/scripts/discover_join.py" "$WORK" "$WORK/sources.tsv"
