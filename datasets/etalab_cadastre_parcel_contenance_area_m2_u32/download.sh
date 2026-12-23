#!/usr/bin/env bash
# Fetch only the parcelles.dbf member byte range (local header + DEFLATE data)
# of 48 pinned Etalab cadastre 2026-09-01 departement parcel shapefile zips.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="etalab_cadastre_parcel_contenance_area_m2_u32"
VINTAGE="2026-09-01"
BASE_URL="https://cadastre.data.gouv.fr/data/etalab-cadastre/$VINTAGE/shp/departements"
API_URL="https://www.data.gouv.fr/api/1/datasets/cadastre/"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
HELPER="$RECIPE_DIR/scripts/cadastre_contenance.py"
UA="openzl-public-datasets-etalab-cadastre/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID vintage=$VINTAGE"

python3 -I "$HELPER" selftest

small_get() {  # small metadata GETs: bounded time and size
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 180 --max-filesize 20000000 --user-agent "$UA" "$@"
}

# 1. License and identity of the data.gouv.fr dataset record.
small_get --header "Accept: application/json" --output "$DOWNLOAD_DIR/datagouv_cadastre.json.part" "$API_URL"
mv "$DOWNLOAD_DIR/datagouv_cadastre.json.part" "$DOWNLOAD_DIR/datagouv_cadastre.json"
python3 -I "$HELPER" check-license "$DOWNLOAD_DIR/datagouv_cadastre.json"

# 2. Vintage directory must still exist and the selection rule must still give the pinned 48 codes.
small_get --output "$DOWNLOAD_DIR/departements_listing.html.part" "$BASE_URL/"
mv "$DOWNLOAD_DIR/departements_listing.html.part" "$DOWNLOAD_DIR/departements_listing.html"
python3 -I "$HELPER" check-selection "$DOWNLOAD_DIR/departements_listing.html" "$SOURCES"

# 3. Per departement: pinned zip size + central directory, then the exact member range.
fetched=0
cached=0
while IFS=$'\t' read -r code zip_bytes member crc csize usize range_end etag; do
  [ "$code" = "departement" ] && continue
  url="$BASE_URL/$code/cadastre-$code-parcelles-shp.zip"
  out="$DOWNLOAD_DIR/cadastre-$code-parcelles-shp.zip.dbf-range"
  want=$((range_end + 1))

  if [ -s "$out" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    python3 -I "$HELPER" check-range "$out" "$SOURCES" "$code"
    cached=$((cached + 1))
    continue
  fi
  rm -f "$out"
  [ "${FORCE_DOWNLOAD:-0}" = "1" ] && rm -f "$out.part"

  # Central directory lives in the last few KB; fail cleanly if size/CRC/sizes drifted.
  tail_file="$DOWNLOAD_DIR/.tail-$code"
  small_get --range "-8192" --dump-header "$tail_file.headers" --output "$tail_file" "$url"
  python3 -I "$HELPER" check-tail "$tail_file" "$tail_file.headers" "$SOURCES" "$code"
  rm -f "$tail_file" "$tail_file.headers"

  # Manual resume (curl -C - cannot be combined with --range): request the
  # remaining sub-range, validate the 206 Content-Range, append what arrived.
  part="$out.part"
  touch "$part"
  attempt=0
  while :; do
    have=$(stat -c %s "$part")
    [ "$have" -eq "$want" ] && break
    if [ "$have" -gt "$want" ]; then
      echo "FATAL: $part larger than pinned range ($have > $want)" >&2
      exit 1
    fi
    attempt=$((attempt + 1))
    if [ "$attempt" -gt 20 ]; then
      echo "FATAL: dep $code range still incomplete after $attempt attempts ($have/$want)" >&2
      exit 1
    fi
    chunk="$part.chunk"
    rm -f "$chunk" "$chunk.headers"
    set +e
    curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
      --range "$have-$range_end" --dump-header "$chunk.headers" --output "$chunk" "$url"
    rc=$?
    set -e
    if [ -s "$chunk" ] && python3 -I "$HELPER" check-headers "$chunk.headers" "$have" "$range_end" "$zip_bytes" >/dev/null; then
      cat "$chunk" >> "$part"
    else
      echo "dep $code attempt $attempt: no valid 206 payload (curl rc=$rc); retrying" >&2
      sleep 5
    fi
    rm -f "$chunk" "$chunk.headers"
  done

  if ! python3 -I "$HELPER" check-range "$part" "$SOURCES" "$code"; then
    rm -f "$part"
    echo "FATAL: dep $code member range failed validation; partial file removed" >&2
    exit 1
  fi
  mv "$part" "$out"
  fetched=$((fetched + 1))
  echo "[$(date -Is)] dep=$code bytes=$want ok"
done < "$SOURCES"

total=$(du -cb "$DOWNLOAD_DIR"/*.dbf-range | tail -1 | cut -f1)
echo "[$(date -Is)] download done dataset=$DATASET_ID fetched=$fetched cached=$cached range_bytes=$total"
