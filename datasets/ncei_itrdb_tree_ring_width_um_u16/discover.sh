#!/usr/bin/env bash
# Re-resolve the pinned file list (sources.tsv). Not part of the download
# path: run it only to refresh the pin, then review the diff of sources.tsv.
#
# Stage 1: parse the NCEI ITRDB regional measurement directory listings into
#          sources.tsv (region, filename, size_bytes, last_modified, url).
# Stage 2: walk the NCEI paleo-search study metadata (bulk ITRDB pages, about
#          4 MB per 100 studies, then per-study queries for files no bulk page
#          listed) and pin declared_variable, data_license_url and study_code
#          for every row (scripts/pin_metadata.py).
# SKIP_LISTINGS=1 re-runs stage 2 only, on the existing sources.tsv.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BASE="https://www.ncei.noaa.gov/pub/data/paleo/treering/measurements"
SEARCH="https://www.ncei.noaa.gov/access/paleo-search/study/search.json"
OUT_DIR="${DISCOVERY_DIR:-/tmp/autocollect/ncei_itrdb_tree_ring_width_um_u16/discovery}"
OUT_TSV="${OUT_TSV:-$RECIPE_DIR/sources.tsv}"
PIN="$RECIPE_DIR/scripts/pin_metadata.py"
REGIONS=(africa asia atlantic australia centralamerica europe southamerica
         northamerica/canada northamerica/mexico northamerica/usa)
CURL=(curl --fail --silent --show-error --location --retry 5 --retry-delay 5
      --retry-all-errors --connect-timeout 30 --speed-limit 1024 --speed-time 120)

mkdir -p "$OUT_DIR/meta"
if [[ "${SKIP_LISTINGS:-0}" != 1 ]]; then
  args=()
  for region in "${REGIONS[@]}"; do
    f="$OUT_DIR/$(echo "$region" | tr / _).html"
    "${CURL[@]}" --output "$f" "$BASE/$region/"
    args+=("$region=$f")
  done
  python3 -I "$RECIPE_DIR/scripts/parse_listing.py" "$OUT_TSV" "${args[@]}"
fi

# Bulk pages: follow page[0].next until it is empty.
url="$SEARCH?dataPublisher=NOAA&dataTypeId=18&searchText=ITRDB&limit=100&skip=0"
n=0
while [[ -n "$url" ]]; do
  f="$OUT_DIR/meta/bulk_$(printf %04d "$n").json"
  [[ -s "$f" ]] || { "${CURL[@]}" --output "$f.part" "$url"; mv "$f.part" "$f"; sleep 1; }
  url=$(python3 -I "$PIN" next "$f")
  n=$((n + 1))
done
echo "bulk pages=$n" >&2
python3 -I "$PIN" pin "$OUT_TSV" "$OUT_DIR/meta"

# Per-study fallback for files no bulk page listed (searchText=<file stem>).
for code in $(python3 -I "$PIN" missing "$OUT_TSV" | sort -u); do
  f="$OUT_DIR/meta/study_$code.json"
  [[ -s "$f" ]] && continue
  # A failed per-study query is not fatal: the file stays no_metadata.
  if "${CURL[@]}" --output "$f.part" "$SEARCH?dataPublisher=NOAA&searchText=$code"; then
    mv "$f.part" "$f"
  else
    rm -f "$f.part"; echo "fallback query failed code=$code" >&2
  fi
  sleep 2
done
python3 -I "$PIN" pin "$OUT_TSV" "$OUT_DIR/meta"
