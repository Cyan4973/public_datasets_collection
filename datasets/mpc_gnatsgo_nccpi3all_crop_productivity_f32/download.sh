#!/usr/bin/env bash
# Download, for the 48 pinned gNATSGO CONUS tiles in sources.tsv, only what is
# needed to decode the nccpi3all COG's own overview IFD 3:
#   tiles/<item>.hdr   bytes [0, header_bytes) of the COG (TIFF IFD chain)
#   tiles/<item>.ifd3  bytes [ifd3_span_start, ifd3_span_end): the 16 Deflate
#                      tiles of IFD 3 (2048x2048 float32) plus GDAL's 4-byte
#                      leaders/trailers between them
# The plan (item ids, hrefs, file sizes, header sha256, IFD-3 tile offsets and
# byte counts) was resolved by discover.sh on 2026-12-19 and is pinned.
#
# Rights/listing evidence first: the STAC collection JSON (license CC0-1.0,
# USDA-NRCS licensor, nccpi3all asset) and one STAC search page used to
# confirm 357 conus items and that every pinned href/file:size is unchanged.
#
# Access: soils/gnatsgo blobs need a short-lived read-only SAS issued
# anonymously by the Planetary Computer (/api/sas/v1/token/soils/gnatsgo; no
# account or key; a bare request returns HTTP 409). It is fetched per run, held
# in a shell variable, refreshed every 20 minutes, and never logged or saved.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mpc_gnatsgo_nccpi3all_crop_productivity_f32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
TILE_DIR="$DOWNLOAD_DIR/tiles"
STAC_DIR="$DOWNLOAD_DIR/stac"
mkdir -p "$LOG_DIR" "$TILE_DIR" "$STAC_DIR"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

export PYTHONDONTWRITEBYTECODE=1
UA="openzl-public-datasets/1.0 ($DATASET_ID)"
COG="$RECIPE_DIR/scripts/gnatsgo_cog.py"
PLAN="$RECIPE_DIR/sources.tsv"
EXPECTED_ITEMS=48
COLLECTION_URL="https://planetarycomputer.microsoft.com/api/stac/v1/collections/gnatsgo-rasters"
SEARCH_URL='https://planetarycomputer.microsoft.com/api/stac/v1/search?collections=gnatsgo-rasters&limit=1000&fields=id,properties.proj:shape,properties.proj:bbox,assets.nccpi3all.href,assets.nccpi3all.file:size'
SAS_ENDPOINT="https://planetarycomputer.microsoft.com/api/sas/v1/token/soils/gnatsgo"

python3 -I "$COG" selftest

# ---- rights + listing (blocking) -------------------------------------------
curl --globoff -fsSL --retry 5 --retry-all-errors --retry-delay 5 --connect-timeout 30 --max-time 120 \
  -A "$UA" -o "$STAC_DIR/collection.json.part" "$COLLECTION_URL"
python3 -I "$COG" check-rights "$STAC_DIR/collection.json.part"
mv "$STAC_DIR/collection.json.part" "$STAC_DIR/collection.json"

curl --globoff -fsSL --retry 5 --retry-all-errors --retry-delay 5 --connect-timeout 30 --max-time 300 \
  -A "$UA" -o "$STAC_DIR/search_nccpi3all.json.part" "$SEARCH_URL"
python3 -I "$COG" check-plan "$PLAN" "$STAC_DIR/search_nccpi3all.json.part"
mv "$STAC_DIR/search_nccpi3all.json.part" "$STAC_DIR/search_nccpi3all.json"
cp "$PLAN" "$DOWNLOAD_DIR/sources.tsv"
n_items="$(tail -n +2 "$PLAN" | grep -c .)"
if [ "$n_items" -ne "$EXPECTED_ITEMS" ]; then
  echo "FATAL: plan has $n_items items, expected $EXPECTED_ITEMS" >&2
  exit 1
fi

# ---- SAS --------------------------------------------------------------------
sas_query=""
sas_time=0
refresh_sas() {
  local now
  now="$(date +%s)"
  if [ -z "$sas_query" ] || [ $((now - sas_time)) -gt 1200 ]; then
    curl --globoff -fsSL --retry 5 --retry-all-errors --retry-delay 3 --connect-timeout 30 --max-time 60 \
      -A "$UA" -o "$DOWNLOAD_DIR/.sas.json" "$SAS_ENDPOINT"
    sas_query="$(python3 -I "$COG" sas "$DOWNLOAD_DIR/.sas.json")"
    rm -f "$DOWNLOAD_DIR/.sas.json"
    sas_time="$now"
    echo "sas_ok account=soils container=gnatsgo"
  fi
}

# fetch_range URL FIRST LAST OUT: one HTTP range GET that must answer 206 with
# exactly LAST-FIRST+1 bytes (a server ignoring Range is rejected by size).
fetch_range() {
  local url="$1" first="$2" last="$3" out="$4" want code
  want=$((last - first + 1))
  rm -f "$out"
  refresh_sas
  code="$(curl --globoff -fsS -r "$first-$last" --retry 10 --retry-delay 5 --retry-all-errors \
      --connect-timeout 30 --speed-limit 1024 --speed-time 120 --max-filesize $((want + 1)) \
      -A "$UA" -o "$out" -w '%{http_code}' "${url}?${sas_query}")" || code="curl_error"
  if [ "$code" != "206" ] || [ ! -f "$out" ] || [ "$(stat -c %s "$out")" -ne "$want" ]; then
    echo "WARN: range fetch failed code=$code bytes=$([ -f "$out" ] && stat -c %s "$out" || echo 0) want=$want" >&2
    rm -f "$out"
    sas_query=""  # force a fresh SAS before the next attempt
    return 1
  fi
}

fetched=0
cached=0
while IFS=$'\t' read -r order item_id href file_size bbox header_bytes header_sha w0 h0 w3 h3 span_start span_end offs cnts fill_est; do
  [ "$order" != "order_index" ] || continue
  hdr="$TILE_DIR/$item_id.hdr"
  span="$TILE_DIR/$item_id.ifd3"
  if [ "${FORCE_DOWNLOAD:-0}" != "1" ] && [ -s "$hdr" ] && [ -s "$span" ] \
      && python3 -I "$COG" check-span "$item_id" "$PLAN" "$hdr" "$span" > /dev/null 2>&1; then
    cached=$((cached + 1))
    echo "cache_hit item=$item_id"
    continue
  fi
  rm -f "$hdr" "$span"
  ok=0
  for attempt in 1 2 3 4; do
    if [ ! -f "$hdr" ]; then
      if fetch_range "$href" 0 $((header_bytes - 1)) "$hdr.part" \
          && python3 -I "$COG" check-header "$item_id" "$PLAN" "$hdr.part"; then
        mv "$hdr.part" "$hdr"
      else
        rm -f "$hdr.part"
        echo "WARN: header attempt $attempt failed item=$item_id" >&2
        sleep 5
        continue
      fi
    fi
    if fetch_range "$href" "$span_start" $((span_end - 1)) "$span.part" \
        && python3 -I "$COG" check-span "$item_id" "$PLAN" "$hdr" "$span.part"; then
      mv "$span.part" "$span"
      ok=1
      break
    fi
    rm -f "$span.part"
    echo "WARN: IFD-3 span attempt $attempt failed item=$item_id" >&2
    sleep 5
  done
  if [ "$ok" != "1" ]; then
    echo "FATAL: could not obtain a valid IFD-3 span for item=$item_id (rerun to retry)" >&2
    exit 1
  fi
  fetched=$((fetched + 1))
  echo "validated item=$item_id order=$order span_bytes=$((span_end - span_start)) ifd5_fill_estimate=$fill_est"
done < "$PLAN"
sas_query=""

# ---- receipts ---------------------------------------------------------------
receipts="$DOWNLOAD_DIR/download_receipts.tsv"
printf 'item_id\thref\theader_bytes\theader_sha256\tifd3_span_start\tifd3_span_end\tifd3_span_sha256\n' > "$receipts.tmp"
count=0
total=0
while IFS=$'\t' read -r order item_id href file_size bbox header_bytes header_sha w0 h0 w3 h3 span_start span_end offs cnts fill_est; do
  [ "$order" != "order_index" ] || continue
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$item_id" "$href" "$header_bytes" \
    "$(sha256sum "$TILE_DIR/$item_id.hdr" | cut -d ' ' -f1)" "$span_start" "$span_end" \
    "$(sha256sum "$TILE_DIR/$item_id.ifd3" | cut -d ' ' -f1)" >> "$receipts.tmp"
  count=$((count + 1))
  total=$((total + header_bytes + span_end - span_start))
done < "$PLAN"
mv "$receipts.tmp" "$receipts"

present="$(find "$TILE_DIR" -maxdepth 1 -type f \( -name '*.hdr' -o -name '*.ifd3' \) | wc -l | tr -d ' ')"
on_disk="$(find "$TILE_DIR" -maxdepth 1 -type f \( -name '*.hdr' -o -name '*.ifd3' \) -printf '%s\n' | awk '{s += $1} END {print s + 0}')"
if [ "$present" -ne $((2 * count)) ] || [ "$on_disk" -ne "$total" ]; then
  echo "FATAL: expected $((2 * count)) files / $total bytes, found $present files / $on_disk bytes" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID items=$count fetched=$fetched cached=$cached tile_bytes=$total"
