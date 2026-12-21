#!/usr/bin/env bash
# Author-time plan resolution (NOT part of download/build/verify). Fetches the
# FAO gismgr L1-RSM-D raster listing (paged, 20 per page), selects every dekad
# FIRST_DEKAD..LAST_DEKAD inclusive (must be contiguous, fully listed and
# created at least 60 days before PIN_DATE), and walks each selected COG's IFD
# chain with small range GETs to pin size, GCS md5/generation, the IFD-6
# position, its tile-table sha256 and the prefix length that holds IFD 6's
# tiles. Output: sources.tsv next to this script. Resolved on 2026-12-21.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PIN_DATE="${PIN_DATE:-2026-12-21}"
FIRST_DEKAD="${FIRST_DEKAD:-2019-01-D1}"
LAST_DEKAD="${LAST_DEKAD:-2024-12-D3}"
WORK="${WORK:-/tmp/autocollect/fao_wapor3_l1_dekadal_relative_soil_moisture_permille_i16/discover}"
mkdir -p "$WORK"
rm -f "$WORK"/page_*.json
BASE="https://data.apps.fao.org/gismgr/api/v2/catalog/workspaces/WAPOR-3/mapsets/L1-RSM-D/rasters"
page=0
while :; do
  f="$WORK/page_$(printf %02d "$page").json"
  curl -fsS --max-time 60 --retry 5 -o "$f" "$BASE?page=$page"
  python3 -I -c 'import json,sys; d=json.load(open(sys.argv[1]))["response"]; sys.exit(0 if d["hasNext"] else 3)' "$f" || break
  page=$((page + 1))
  [ "$page" -lt 40 ] || { echo "too many pages" >&2; exit 1; }
done
python3 -I "$RECIPE_DIR/scripts/discover.py" "$WORK" "$PIN_DATE" "$FIRST_DEKAD" "$LAST_DEKAD" "$RECIPE_DIR/sources.tsv"
