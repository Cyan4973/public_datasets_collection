#!/usr/bin/env bash
# Metadata-only scene resolution for mpc_landsat_c2_l2sp_st_cdist_cloud_distance_i16
# (no full raster payload).
#
# For each of 8 fixed WRS-2 path/rows (one per cloud regime / biome, with a
# per-region target cloud cover) it runs a Planetary Computer STAC search on
# the landsat-c2-l2 collection (Landsat 8 or 9 OLI-TIRS, L2SP, Tier 1,
# 2023-01-01..2025-12-31, 3 <= eo:cloud_cover <= 30) and applies the scene
# rule in scripts/stac_select.py: closest cloud cover to the region target,
# then earliest datetime, then id. With an anonymous Planetary Computer SAS it
# then HEADs the chosen ST_CDIST blob (exact Content-Length, Azure
# Content-MD5), range-reads its first 128 KiB to validate the IFD-0 structure
# (int16, SampleFormat 2, Deflate, Predictor 1, tiled, no sparse tiles,
# GDAL_NODATA -9999, shape == STAC proj:shape), and range-reads the tiles of
# the 1/8 overview (IFD 3, ~100-250 KiB) for a selection-time estimate of the
# fill, zero and >255 fractions (width honesty; the build recomputes all of
# it at full resolution).
#
# Output: $DATA_DIR/downloads/<id>/discovered_sources.tsv plus a timestamped
# copy under $DATA_DIR/logs/<id>/. The run of 2026-12-21 produced the plan
# pinned in sources.tsv; download.sh uses only that file.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mpc_landsat_c2_l2sp_st_cdist_cloud_distance_i16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
mkdir -p "$LOG_DIR" "$DOWNLOAD_DIR"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/discover.$RUN_TS.log" "$LOG_DIR/discover.latest.log") 2>&1
echo "[$(date -Is)] discover start dataset=$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
HELPER="$RECIPE_DIR/scripts/stac_select.py"
UA="openzl-public-datasets/1.0 ($DATASET_ID)"
STAC_SEARCH="https://planetarycomputer.microsoft.com/api/stac/v1/search"
SAS_ENDPOINT="https://planetarycomputer.microsoft.com/api/sas/v1/token/landsateuwest/landsat-c2"
OUT="$DOWNLOAD_DIR/discovered_sources.tsv"
MAX_PAGES=10

# region_id, label, wrs_path, wrs_row, cloud target (%)
cat > "$WORK/regions.tsv" <<'EOF'
great_sand_sea_egypt_libya	Great Sand Sea and Siwa-Jaghbub depressions, Egypt-Libya border (hyper-arid, sparse cloud)	181	040	5
gangetic_plain_india	Gangetic plain and Terai, Uttar Pradesh, India and Nepal (monsoon/winter regimes)	143	041	8
southern_tablelands_australia	Southern Tablelands and Canberra, New South Wales-ACT, Australia (southern mid-latitude)	091	084	10
california_coast_usa	San Francisco Bay and Pacific coast, California, USA (marine stratocumulus over ocean and land)	044	034	15
amazon_manaus_brazil	Central Amazon rainforest and Rio Negro-Solimoes confluence near Manaus, Brazil (tropical broken convective cumulus)	231	062	15
highveld_south_africa	Highveld, Gauteng-Mpumalanga, South Africa (subtropical summer convection)	170	078	20
cook_inlet_alaska_usa	Cook Inlet, Susitna valley and Alaska Range, south-central Alaska, USA (boreal, high latitude)	069	017	20
irish_sea_ireland_wales	Eastern Ireland, the Irish Sea and west Wales (maritime North Atlantic frontal/showery cloud)	206	023	25
EOF

stac_post() {  # stac_post <body.json> <out.json>
  curl --globoff -fsS --retry 6 --retry-all-errors --retry-delay 5 --connect-timeout 30 --max-time 180 \
    -A "$UA" -X POST -H 'Content-Type: application/json' --data-binary @"$1" -o "$2" "$STAC_SEARCH"
}

stac_get() {  # stac_get <href> <out.json>
  curl --globoff -fsS --retry 6 --retry-all-errors --retry-delay 5 --connect-timeout 30 --max-time 180 \
    -A "$UA" -o "$2" "$1"
}

: > "$WORK/chosen.tsv"
while IFS=$'\t' read -r region label path row target; do
  key="p${path}r${row}"
  page=1
  body="$WORK/$key.body.1.json"
  python3 "$HELPER" body "$path" "$row" > "$body"
  stac_post "$body" "$WORK/$key.page.1.json"
  pages="$WORK/$key.page.1.json"
  while :; do
    next="$(python3 "$HELPER" next "$body" "$WORK/$key.page.$page.json")"
    [ -n "$next" ] || break
    if [ "$page" -ge "$MAX_PAGES" ]; then
      echo "FATAL: more than $MAX_PAGES result pages for $key" >&2
      exit 1
    fi
    page=$((page + 1))
    case "$next" in
      "GET "*) stac_get "${next#GET }" "$WORK/$key.page.$page.json" ;;
      *) body="$WORK/$key.body.$page.json"; printf '%s' "$next" > "$body"; stac_post "$body" "$WORK/$key.page.$page.json" ;;
    esac
    pages="$pages $WORK/$key.page.$page.json"
    sleep 0.3
  done
  # shellcheck disable=SC2086
  picked="$(python3 "$HELPER" pick "$target" $pages)"
  if [ -z "$picked" ]; then
    echo "FATAL: no qualifying scene for region=$region path/row=$path/$row" >&2
    exit 1
  fi
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$region" "$label" "$path" "$row" "$target" "$picked" >> "$WORK/chosen.tsv"
  echo "chosen region=$region path/row=$path/$row target=$target $(printf '%s' "$picked" | cut -f1,3-10 | tr '\t' ' ')"
  sleep 0.3
done < "$WORK/regions.tsv"
echo "stac_done scenes=$(wc -l < "$WORK/chosen.tsv" | tr -d ' ')"

curl --globoff -fsSL --retry 5 --retry-all-errors --retry-delay 3 --connect-timeout 30 --max-time 60 \
  -A "$UA" -o "$WORK/sas.json" "$SAS_ENDPOINT"
sas_query="$(python3 "$HELPER" sas "$WORK/sas.json")"
rm -f "$WORK/sas.json"

printf 'region_id\tregion_label\twrs_path\twrs_row\tcloud_target\titem_id\tproduct_id\tplatform\tdatetime\tcloud_cover\tcloud_cover_land\tsun_elevation\tproj_rows\tproj_cols\tcandidates\turl\tsize_bytes\tcontent_md5_b64\tovr_fill\tovr_zero\tovr_gt255\tovr_max\n' > "$OUT.tmp"
while IFS=$'\t' read -r region label path row target item_id product_id platform when cloud land sun prows pcols candidates href; do
  headers="$(curl --globoff -fsSI --retry 5 --retry-all-errors --retry-delay 3 --connect-timeout 30 --max-time 60 \
    -A "$UA" "${href}?${sas_query}" | tr -d '\r')"
  size="$(printf '%s\n' "$headers" | awk 'tolower($1)=="content-length:" {print $2}' | tail -1)"
  md5="$(printf '%s\n' "$headers" | awk 'tolower($1)=="content-md5:" {print $2}' | tail -1)"
  case "$size" in ''|*[!0-9]*) echo "FATAL: no Content-Length for $href" >&2; exit 1 ;; esac
  [ -n "$md5" ] || { echo "FATAL: no Content-MD5 for $href" >&2; exit 1; }
  if [ "$size" -lt 2000000 ] || [ "$size" -gt 60000000 ]; then
    echo "FATAL: implausible COG size $size for $href" >&2
    exit 1
  fi
  curl --globoff -fsS --retry 5 --retry-all-errors --retry-delay 3 --connect-timeout 30 --max-time 60 \
    -A "$UA" -r 0-131071 -o "$WORK/head.bin" "${href}?${sas_query}"
  read -r tw th first last <<< "$(python3 "$HELPER" ovr-range "$WORK/head.bin")"
  if [ "$tw" != "$pcols" ] || [ "$th" != "$prows" ]; then
    echo "FATAL: $href IFD0 ${tw}x${th} differs from STAC proj:shape ${prows}x${pcols} (rows x cols)" >&2
    exit 1
  fi
  if [ $((last - first)) -gt 2000000 ]; then
    echo "FATAL: overview range too large ($first-$last) for $href" >&2
    exit 1
  fi
  curl --globoff -fsS --retry 5 --retry-all-errors --retry-delay 3 --connect-timeout 30 --max-time 120 \
    -A "$UA" -r "$first-$last" -o "$WORK/ovr.bin" "${href}?${sas_query}"
  stats="$(python3 "$HELPER" ovr-stats "$WORK/head.bin" "$WORK/ovr.bin" "$first")"
  read -r of oz og om <<< "$(python3 -c 'import json,sys; d=json.loads(sys.argv[1]); print(d["ovr_fill"], d["ovr_zero"], d["ovr_gt255"], d["ovr_max"])' "$stats")"
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' \
    "$region" "$label" "$path" "$row" "$target" "$item_id" "$product_id" "$platform" "$when" "$cloud" "$land" "$sun" \
    "$prows" "$pcols" "$candidates" "$href" "$size" "$md5" "$of" "$oz" "$og" "$om" >> "$OUT.tmp"
  echo "head item=$item_id bytes=$size content_md5=$md5 ifd0=${tw}x${th} overview=$stats"
done < "$WORK/chosen.tsv"
sas_query=""
mv "$OUT.tmp" "$OUT"
cp "$OUT" "$LOG_DIR/discovered_sources.$RUN_TS.tsv"
python3 - "$OUT" <<'PY'
import csv, sys
rows = list(csv.DictReader(open(sys.argv[1], encoding="utf-8"), delimiter="\t"))
dl = sum(int(r["size_bytes"]) for r in rows)
out = sum(2 * int(r["proj_rows"]) * int(r["proj_cols"]) for r in rows)
print(f"discover_summary scenes={len(rows)} download_bytes={dl} primary_bytes={out}")
if out > 1_000_000_000:
    raise SystemExit(f"FATAL: primary output {out} would exceed 1e9")
PY
echo "[$(date -Is)] discover done dataset=$DATASET_ID plan=$OUT"
