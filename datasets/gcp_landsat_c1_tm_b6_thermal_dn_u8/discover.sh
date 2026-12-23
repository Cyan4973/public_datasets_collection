#!/usr/bin/env bash
# Resolve the pinned scene list (sources.tsv) for gcp_landsat_c1_tm_b6_thermal_dn_u8.
# Metadata only: GCS JSON-API prefix listings, the small MTL.txt files of the
# candidate scenes, and the object resources (size, md5Hash, generation) of
# the chosen B6.TIF / MTL.txt. No raster is fetched. Run once at authoring time
# (2026-12-22); download.sh never re-runs it, it only consumes sources.tsv.
#
# Usage: bash discover.sh [WORK_DIR]   (default /tmp/autocollect/<id>/discover)
#   writes WORK_DIR/sources.tsv; copy it into the recipe directory to re-pin.
#
# Selection rule, per fixed WRS-2 path/row site (SITES below):
#   1. list gs://gcp-public-data-landsat/LT05/01/PPP/RRR/ and keep product
#      directories named LT05_L1TP_PPPRRR_YYYYMMDD_yyyymmdd_01_T1 (Landsat-5
#      TM, Collection 1, L1TP, Tier 1; L1GS/L1GT and Tier 2 are excluded);
#   2. keep those acquired in the site's target calendar months;
#   3. fetch each candidate's MTL.txt, validate it (mtl.py), and take the
#      lowest CLOUD_COVER, then highest SUN_ELEVATION, then product id;
#      CLOUD_COVER must be <= 10.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="gcp_landsat_c1_tm_b6_thermal_dn_u8"
WORK="${1:-/tmp/autocollect/$DATASET_ID/discover}"
HELPER="$RECIPE_DIR/scripts/select_scenes.py"
API="https://storage.googleapis.com/storage/v1/b/gcp-public-data-landsat/o"
OBJ="https://storage.googleapis.com/gcp-public-data-landsat"
mkdir -p "$WORK/listings" "$WORK/mtl" "$WORK/objects"
export PYTHONDONTWRITEBYTECODE=1

# site_id  path  row  target_months  label
SITES="$(cat <<'EOF'
colorado_desert	038	037	06	Lower Colorado River / Sonoran desert, Arizona-California (33.2N 114.2W), June
great_basin	040	034	01	Great Basin ranges and playas, Nevada (37.5N 116.0W), January
cascades	046	027	08	Puget Sound and Cascade Range glaciers, Washington (47.4N 121.9W), August
fezzan_sahara	186	041	04	Fezzan sand seas and plateaus, Sahara, Libya (27.4N 15.7E), April
amazon_manaus	231	062	07,08	Amazon rainforest and rivers near Manaus, Brazil (2.9S 60.6W), July-August
saskatchewan_boreal	037	021	07	Boreal forest and lakes, Saskatchewan (55.9N 104.2W), July
alaska_north_slope	076	011	06,07,08	Arctic coastal tundra and thaw lakes, North Slope, Alaska (69.6N 153.1W), June-August
iowa_cropland	026	031	07	Corn Belt cropland, Iowa (41.8N 93.0W), July
central_australia	102	076	10	Arid ranges and sand plains, Northern Territory, Australia (23.1S 134.3E), October
himalaya	141	040	11	High Himalaya and Tibetan plateau, Nepal-China (28.9N 85.6E), November
patagonia	231	093	01,02	Northern Patagonian Andes and ice fields, Chile-Argentina (47.5S 72.2W), January-February
sahel	195	051	11,12	Sahel savanna and cropland, Burkina Faso (13.0N 1.5W), November-December
paris_basin	199	026	06,07,08	Paris basin cropland and city, France (48.9N 2.3E), June-August
everglades	015	042	02,03	Everglades wetland and Miami, Florida (26.0N 80.4W), February-March
gobi	131	030	09	Gobi desert steppe, Inner Mongolia (43.2N 105.3E), September
sanjiang_winter	113	027	01,02	Frozen Sanjiang plain and Amur forests, Heilongjiang-Russia (47.4N 134.6E), January-February
highveld	170	078	06,07	Highveld grassland and Johannesburg, South Africa (26.0S 28.5E), June-July
EOF
)"

fetch() {  # fetch <url> <out>: small metadata request, kept if already present
  [ -s "$2" ] && return 0
  curl --globoff -fsS --retry 5 --retry-all-errors --retry-delay 3 --connect-timeout 30 --max-time 120 \
    -o "$2.part" "$1"
  mv "$2.part" "$2"
}

printf 'site_id\twrs_path\twrs_row\ttarget_months\tlabel\tproduct_id\tn_candidates\tcloud_cover\tsun_elevation\tdate_acquired\tthermal_lines\tthermal_samples\tb6_size\tb6_md5_b64\tb6_generation\tmtl_size\tmtl_md5_b64\tmtl_generation\n' > "$WORK/sources.tsv.tmp"
while IFS=$'\t' read -r site path row months label; do
  [ -n "$site" ] || continue
  ids="$WORK/listings/${path}${row}.ids"
  if [ ! -s "$ids" ]; then
    next_cursor=""
    page=0
    pages=()
    while :; do
      url="$API?prefix=LT05/01/$path/$row/&delimiter=/&maxResults=1000&fields=prefixes,nextPageToken"
      [ -n "$next_cursor" ] && url="$url&pageToken=$next_cursor"
      out="$WORK/listings/${path}${row}.p$page.json"
      rm -f "$out"
      fetch "$url" "$out"
      pages+=("$out")
      next_cursor="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("nextPageToken",""))' "$out")"
      [ -n "$next_cursor" ] || break
      page=$((page + 1))
    done
    python3 "$HELPER" prefixes "${pages[@]}" > "$ids.tmp"
    mv "$ids.tmp" "$ids"
  fi
  cands="$WORK/listings/${site}.candidates"
  python3 "$HELPER" candidates "$months" "$ids" > "$cands"
  n=0
  while read -r pid; do
    fetch "$OBJ/LT05/01/$path/$row/$pid/${pid}_MTL.txt" "$WORK/mtl/${pid}_MTL.txt"
    n=$((n + 1))
  done < "$cands"
  pick="$(python3 "$HELPER" pick "$site" "$WORK/mtl" "$cands")"
  pid="${pick%%$'\t'*}"
  metas=""
  for suffix in B6.TIF MTL.txt; do
    name="LT05/01/$path/$row/$pid/${pid}_$suffix"
    jf="$WORK/objects/${pid}_$suffix.json"
    fetch "$API/$(python3 -c 'import sys,urllib.parse; print(urllib.parse.quote(sys.argv[1], safe=""))' "$name")" "$jf"
    metas="$metas"$'\t'"$(python3 "$HELPER" objmeta "$jf" "$name")"
  done
  printf '%s\t%s\t%s\t%s\t%s\t%s%s\n' "$site" "$path" "$row" "$months" "$label" "$pick" "$metas" >> "$WORK/sources.tsv.tmp"
  echo "site=$site candidates=$n pick=$pick"
done <<< "$SITES"
mv "$WORK/sources.tsv.tmp" "$WORK/sources.tsv"
echo "wrote $WORK/sources.tsv"
