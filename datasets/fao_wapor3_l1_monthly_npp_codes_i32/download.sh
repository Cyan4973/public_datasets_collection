#!/usr/bin/env bash
# Download, for the 105 pinned FAO WaPOR v3 L1-NPP-M monthly COGs listed in
# sources.tsv (2018-01 .. 2026-09), ONLY the byte prefix [0, prefix_bytes) of
# each file: GDAL's COG layout (IFDS_BEFORE_DATA, smallest overview first)
# puts the full IFD chain, all tile tables, and the LZW tiles of overview
# IFDs 9..6 there. IFD 6 (1920x960 Int32) is what build.sh decodes. Prefixes
# total 427,548,608 bytes (3.70-4.40 MB per month, ~0.09% of the 457 GB of
# full-resolution files).
#
# Before any prefix: the FAO data catalog record (CC-BY-4.0 grant) and the
# gismgr mapset + paged raster listing must still describe every pinned month
# with the pinned URL and size. Per month: HEAD must report the pinned
# Content-Length and GCS md5 (x-goog-hash; detects upstream reprocessing), the
# range GET must answer 206 with exactly prefix_bytes, and the prefix must pass
# scripts/wapor_cog.py check-prefix (BigTIFF, 10-IFD chain, Int32/LZW/no
# predictor/256 tiles/GDAL_NODATA -9999 on every IFD, scale 0.001, IFD-6
# offset and tile-table sha256 as pinned, GDAL block leaders/trailers, every
# IFD-6 tile LZW-decodes, value bounds and fill guard) before it is renamed
# into place. Re-runs skip prefixes that already validate.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="fao_wapor3_l1_monthly_npp_codes_i32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
PREFIX_DIR="$DOWNLOAD_DIR/prefixes"
META_DIR="$DOWNLOAD_DIR/metadata"
mkdir -p "$LOG_DIR" "$PREFIX_DIR" "$META_DIR"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

export PYTHONDONTWRITEBYTECODE=1
UA="openzl-public-datasets/1.0 ($DATASET_ID)"
COG="$RECIPE_DIR/scripts/wapor_cog.py"
PLAN="$RECIPE_DIR/sources.tsv"
EXPECTED_MONTHS=105
EXPECTED_PREFIX_BYTES=427548608
CKAN_URL='https://data.apps.fao.org/catalog/api/3/action/package_search?q=title:%22Net%20primary%20production%20(Global%20-%20Monthly%22'
MAPSET_URL="https://data.apps.fao.org/gismgr/api/v2/catalog/workspaces/WAPOR-3/mapsets/L1-NPP-M"
LIST_URL="$MAPSET_URL/rasters"

python3 -I "$COG" selftest

small_get() {  # url out
  curl --globoff -fsS --retry 5 --retry-all-errors --retry-delay 5 --connect-timeout 30 --max-time 120 \
    -A "$UA" -o "$2.part" "$1"
  mv "$2.part" "$2"
}

# ---- rights + listing (blocking) -------------------------------------------
small_get "$CKAN_URL" "$META_DIR/ckan_package_search.json"
python3 -I "$COG" check-rights "$META_DIR/ckan_package_search.json"
small_get "$MAPSET_URL" "$META_DIR/mapset.json"
rm -f "$META_DIR"/rasters_page_*.json
page=0
while :; do
  f="$META_DIR/rasters_page_$(printf %02d "$page").json"
  small_get "$LIST_URL?page=$page" "$f"
  python3 -I -c 'import json,sys; d=json.load(open(sys.argv[1]))["response"]; sys.exit(0 if d["hasNext"] else 3)' "$f" || break
  page=$((page + 1))
  [ "$page" -lt 30 ] || { echo "FATAL: listing has more than 30 pages" >&2; exit 1; }
done
python3 -I "$COG" check-listing "$PLAN" "$META_DIR/mapset.json" "$META_DIR"/rasters_page_*.json
cp "$PLAN" "$DOWNLOAD_DIR/sources.tsv"
n_months="$(tail -n +2 "$PLAN" | grep -c .)"
[ "$n_months" -eq "$EXPECTED_MONTHS" ] || { echo "FATAL: plan has $n_months months, expected $EXPECTED_MONTHS" >&2; exit 1; }

# ---- prefixes -----------------------------------------------------------------
remote_matches() {  # url size md5 -> 0 if HEAD reports the pinned size and md5
  local hdr len md5
  hdr="$(curl --globoff -fsSI --retry 5 --retry-all-errors --retry-delay 5 --max-time 60 -A "$UA" "$1" | tr -d '\r')"
  len="$(printf '%s\n' "$hdr" | awk -F': ' 'tolower($1)=="content-length"{v=$2} END{print v}')"
  md5="$(printf '%s\n' "$hdr" | awk -F': ' 'tolower($1)=="x-goog-hash" && $2 ~ /^md5=/ {sub(/^md5=/, "", $2); v=$2} END{print v}')"
  [ "$len" = "$2" ] && [ "$md5" = "$3" ] && return 0
  echo "FATAL: upstream object changed (FAO reprocessing?): $1 content-length=$len md5=$md5 (pinned $2 $3)" >&2
  return 1
}

fetched=0
cached=0
while IFS=$'\t' read -r -u 3 month code url fsize md5 gen created updated pbytes ifdoff asha tbytes; do
  [ "$month" != "month" ] || continue
  out="$PREFIX_DIR/$code.prefix"
  if [ "${FORCE_DOWNLOAD:-0}" != "1" ] && [ -s "$out" ] \
      && python3 -I "$COG" check-prefix "$PLAN" "$month" "$out" > /dev/null 2>&1; then
    cached=$((cached + 1))
    echo "cache_hit month=$month"
    continue
  fi
  rm -f "$out"
  remote_matches "$url" "$fsize" "$md5" || exit 1
  ok=0
  for attempt in 1 2 3 4 5; do
    rm -f "$out.part"
    code_http="$(curl --globoff -fsS -r "0-$((pbytes - 1))" --retry 10 --retry-delay 5 --retry-all-errors \
        --connect-timeout 30 --speed-limit 1024 --speed-time 120 --max-filesize $((pbytes + 1)) \
        -A "$UA" -o "$out.part" -w '%{http_code}' "$url")" || code_http="curl_error"
    got="$([ -f "$out.part" ] && stat -c %s "$out.part" || echo 0)"
    if [ "$code_http" = "206" ] && [ "$got" -eq "$pbytes" ] \
        && python3 -I "$COG" check-prefix "$PLAN" "$month" "$out.part"; then
      mv "$out.part" "$out"
      ok=1
      break
    fi
    echo "WARN: month=$month attempt=$attempt http=$code_http bytes=$got want=$pbytes" >&2
    sleep 5
  done
  rm -f "$out.part"
  [ "$ok" = "1" ] || { echo "FATAL: could not obtain a valid prefix for $month (rerun to retry)" >&2; exit 1; }
  fetched=$((fetched + 1))
done 3< "$PLAN"

# ---- receipts -------------------------------------------------------------------
receipts="$DOWNLOAD_DIR/download_receipts.tsv"
printf 'month\traster_code\tprefix_bytes\tprefix_sha256\tupstream_md5_b64\n' > "$receipts.tmp"
count=0
total=0
while IFS=$'\t' read -r -u 3 month code url fsize md5 gen created updated pbytes ifdoff asha tbytes; do
  [ "$month" != "month" ] || continue
  f="$PREFIX_DIR/$code.prefix"
  printf '%s\t%s\t%s\t%s\t%s\n' "$month" "$code" "$pbytes" "$(sha256sum "$f" | cut -d' ' -f1)" "$md5" >> "$receipts.tmp"
  count=$((count + 1))
  total=$((total + pbytes))
done 3< "$PLAN"
mv "$receipts.tmp" "$receipts"
present="$(find "$PREFIX_DIR" -maxdepth 1 -type f -name '*.prefix' | wc -l | tr -d ' ')"
on_disk="$(find "$PREFIX_DIR" -maxdepth 1 -type f -name '*.prefix' -printf '%s\n' | awk '{s += $1} END {print s + 0}')"
stray="$(find "$PREFIX_DIR" -maxdepth 1 -type f ! -name '*.prefix' | wc -l | tr -d ' ')"
if [ "$present" -ne "$count" ] || [ "$on_disk" -ne "$EXPECTED_PREFIX_BYTES" ] || [ "$total" -ne "$EXPECTED_PREFIX_BYTES" ] || [ "$stray" -ne 0 ]; then
  echo "FATAL: expected $count prefixes / $EXPECTED_PREFIX_BYTES bytes, found $present / $on_disk (stray=$stray)" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID months=$count fetched=$fetched cached=$cached prefix_bytes=$on_disk"
