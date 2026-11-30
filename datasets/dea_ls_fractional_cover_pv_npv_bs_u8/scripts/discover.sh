#!/usr/bin/env bash
# Authoring-time scene selection for dea_ls_fractional_cover_pv_npv_bs_u8.
# NOT run by download.sh: its result is pinned in sources.tsv.
#
#   bash scripts/discover.sh OUT_DIR
#
# 1. STAC item search (DEA Explorer) per biome box: collection ga_ls_fc_3,
#    platform landsat-8, eo:cloud_cover < 2, one query per month Jun-Oct 2021
#    (limit 100; select_plan.py fails if a page was truncated).
# 2. scripts/select_plan.py candidates: client-side filters (dataset_version
#    2.5.1, maturity final, fmask:water < 1, scene centre inside the box), the
#    4 best-ranked distinct path/rows per box.
# 3. For each candidate, range-GET the PV COG prefix holding the TIFF header
#    and the overview tiles (everything before the first full-resolution
#    tile) and the .sha1 sidecar; HEAD the three band files for sizes.
# 4. scripts/select_plan.py choose: decode the first overview, keep the
#    candidate with the lowest nodata (255) share per box, write sources.tsv.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT="${1:?usage: discover.sh OUT_DIR}"
mkdir -p "$OUT/stac" "$OUT/probe"
STAC="https://explorer.dea.ga.gov.au/stac/search"
FILTER="platform='landsat-8' AND \"eo:cloud_cover\"<2"

while IFS=$'\t' read -r region bbox; do
  [ "$region" != "region" ] || continue
  for month in 06 07 08 09 10; do
    last=30; case "$month" in 07|08|10) last=31 ;; esac
    curl -fsS --max-time 120 --retry 5 --retry-delay 10 -G "$STAC" \
      --data-urlencode "collections=ga_ls_fc_3" --data-urlencode "limit=100" \
      --data-urlencode "bbox=$bbox" --data-urlencode "datetime=2021-$month-01T00:00:00Z/2021-$month-${last}T23:59:59Z" \
      --data-urlencode "filter-lang=cql2-text" --data-urlencode "filter=$FILTER" \
      -o "$OUT/stac/$region.$month.json"
  done
  echo "stac region=$region bbox=$bbox"
done < "$RECIPE_DIR/regions.tsv"

python3 -I -B "$RECIPE_DIR/scripts/select_plan.py" candidates "$RECIPE_DIR/regions.tsv" "$OUT" > "$OUT/candidates.tsv"

tail -n +2 "$OUT/candidates.tsv" | while IFS=$'\t' read -r region title rest; do
  base="$(printf '%s' "$rest" | awk -F'\t' '{print $NF}')"
  hdr="$OUT/probe/${title}_pv.head"
  curl -fsS --max-time 60 -r 0-65535 -o "$hdr" "${base}_pv.tif"
  first="$(python3 -I -B "$RECIPE_DIR/scripts/select_plan.py" first-tile "$hdr")"
  curl -fsS --max-time 120 -r "0-$((first - 1))" -o "$OUT/probe/${title}_pv.prefix" "${base}_pv.tif"
  curl -fsS --max-time 60 -o "$OUT/probe/${title}.sha1" "${base}.sha1"
  for band in pv npv bs; do
    size="$(curl -fsSI --max-time 60 "${base}_${band}.tif" | tr -d '\r' | awk 'tolower($1)=="content-length:"{print $2}')"
    printf '%s\t%s\n' "$band" "$size" >> "$OUT/probe/${title}.sizes"
  done
  echo "probed $title first_tile_offset=$first"
done

python3 -I -B "$RECIPE_DIR/scripts/select_plan.py" choose "$RECIPE_DIR/regions.tsv" "$OUT" > "$OUT/sources.tsv"
echo "wrote $OUT/sources.tsv"
