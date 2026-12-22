#!/usr/bin/env bash
# Download the 24 pinned Geobasis NRW 3D-Messdaten LAZ tiles (plus the folder
# listing, the tile metadata zip and the two documentation PDFs).
#
# 1. Fetch the opengeodata.nrw.de XML folder listing and 3dm_meta.zip
#    (3dm_nw.csv); both are republished weekly, so a changed digest is only a
#    warning. Every pinned tile must still be listed with its pinned size and
#    timestamp and still carry its pinned Aktualitaet (fatal otherwise).
# 2. Fetch the license PDF and the Nutzerinformationen PDF (strict sha256).
# 3. Fetch each pinned tile with resumable curl into a .part file (outer retry
#    loop), validate it (exact size, LAS 1.2 header: system id 'Geobasis NRW',
#    LAStools, PDRF 1 compressed, 28-byte records, scale 0.01, pinned point
#    count / points-by-return / creation day / LASzip version, LASzip
#    compressor 2 with POINT10 v2 + GPSTIME11 v2 and 50,000-point chunks,
#    bbox inside the tile, chunk-table pointer inside the file, pinned sha256
#    when sources.tsv carries one), then rename. Digests go to
#    downloads/<id>/meta/sha256.tsv.
# Re-runs skip tiles that already validate and resume partial .part files.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="geobasis_nrw_3dm_als_fullwave_echo_pulse_width_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
TOOL="$RECIPE_DIR/scripts/nrw_tiles.py"
BASE="https://www.opengeodata.nrw.de/produkte/geobasis/hm/3dm_l_las/3dm_l_las"
LISTING_SHA256="317aa3ca06f4ed54085c10d8d8430228d5198465b03d58d119a1756b2129f7e1"
META_SHA256="6911f8651b1e12bad7b5e594c0a290af8e899a06914512a80633792ac0790de7"
LICENSE_URL="https://www.bezreg-koeln.nrw.de/system/files/media/document/file/lizenzbedingungen_geobasis_nrw.pdf"
LICENSE_BYTES=40881
LICENSE_SHA256="313f49bd6e7ac00e1408a43c71c9a6f3c69c80e5a2426931f57a7fd8a5549dce"
USERINFO_URL="https://www.bezreg-koeln.nrw.de/system/files/media/document/file/geobasis_hm_3dm_nutzerinfo_3d-messdaten_aus_dem_laserscanning.pdf"
USERINFO_BYTES=424827
USERINFO_SHA256="d08d1aa2da165310f586aebd79538adb5b9829b05228552e19ec4ef6e0cd07b6"
EXPECTED_TILES=24
EXPECTED_TILE_BYTES=1656925588
UA="openzl-public-datasets-geobasis-nrw-3dm/1.0"
CURL_COMMON=(--fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors
  --speed-limit 1024 --speed-time 120 --user-agent "$UA")
OUTER_ATTEMPTS=6

mkdir -p "$DOWNLOAD_DIR/meta" "$DOWNLOAD_DIR/laz" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$TOOL" self-test

# 1./2. Small files (bounded with --max-time: a few MB at most).
fetch_small() {  # name url expected_sha strict|lenient [expected_bytes]
  local name="$1" url="$2" sha="$3" mode="$4" bytes="${5:-}" out="$DOWNLOAD_DIR/meta/$1"
  if [ "$mode" = "lenient" ] || [ ! -s "$out" ] || { [ -n "$bytes" ] && [ "$(stat -c %s "$out")" != "$bytes" ]; }; then
    rm -f "$out.part"
    curl "${CURL_COMMON[@]}" --max-time 600 -o "$out.part" "$url"
    mv "$out.part" "$out"
  fi
  local got
  got="$(sha256sum "$out" | cut -d' ' -f1)"
  if [ "$got" = "$sha" ]; then
    echo "meta=$name bytes=$(stat -c %s "$out") sha256=ok"
  elif [ "$mode" = "strict" ]; then
    echo "FATAL: $name sha256 $got differs from pinned $sha" >&2
    exit 1
  else
    echo "WARNING: $name sha256 $got differs from the authoring-time digest (republished upstream; size $(stat -c %s "$out"))"
  fi
}
fetch_small "listing.xml" "$BASE/" "$LISTING_SHA256" lenient
fetch_small "3dm_meta.zip" "$BASE/3dm_meta.zip" "$META_SHA256" lenient
fetch_small "lizenzbedingungen_geobasis_nrw.pdf" "$LICENSE_URL" "$LICENSE_SHA256" strict "$LICENSE_BYTES"
fetch_small "geobasis_hm_3dm_nutzerinfo_3d-messdaten_aus_dem_laserscanning.pdf" "$USERINFO_URL" "$USERINFO_SHA256" strict "$USERINFO_BYTES"
head -c 5 "$DOWNLOAD_DIR/meta/lizenzbedingungen_geobasis_nrw.pdf" | grep -q '%PDF-' || { echo "FATAL: license is not a PDF" >&2; exit 1; }
python3 -I "$TOOL" check-selection --listing "$DOWNLOAD_DIR/meta/listing.xml" \
  --meta "$DOWNLOAD_DIR/meta/3dm_meta.zip" --sources "$SOURCES"

# Liveness: one-byte range GET on the first pinned tile.
first_url="$(awk -F'\t' 'NR==2{print $13}' "$SOURCES")"
live_ok=0
for attempt in 1 2 3 4 5; do
  if curl "${CURL_COMMON[@]}" --max-time 120 --range 0-0 --output /dev/null "$first_url"; then
    live_ok=1; break
  fi
  echo "liveness retry attempt=$attempt" >&2
  sleep $((attempt * 10))
done
[ "$live_ok" = "1" ] || { echo "FATAL: www.opengeodata.nrw.de not reachable" >&2; exit 1; }
echo "liveness=ok"

# 3. Tiles.
SHA_FILE="$DOWNLOAD_DIR/meta/sha256.tsv"
touch "$SHA_FILE"
record_sha() {
  local name="$1" digest="$2"
  grep -v -F "$name"$'\t' "$SHA_FILE" > "$SHA_FILE.tmp" || true
  printf '%s\t%s\n' "$name" "$digest" >> "$SHA_FILE.tmp"
  sort "$SHA_FILE.tmp" > "$SHA_FILE"
  rm -f "$SHA_FILE.tmp"
}

total=$(($(wc -l < "$SOURCES") - 1))
[ "$total" = "$EXPECTED_TILES" ] || { echo "FATAL: sources.tsv has $total tiles, expected $EXPECTED_TILES" >&2; exit 1; }
sum_bytes=0
done_count=0
# Fields are split on \x1f, not tab: tab is IFS whitespace, so bash would merge
# consecutive tabs and shift columns when a field (e.g. sha256) is empty.
while IFS=$'\x1f' read -r year rank tile aktualitaet file_name size_bytes listing_ts point_count pbr creation lzver sha256 url; do
  [ "$year" = "year" ] && continue
  case "$url" in
    "$BASE/$file_name") ;;
    *) echo "FATAL: malformed sources.tsv row for $tile (url='$url')" >&2; exit 1 ;;
  esac
  case "$size_bytes" in ''|*[!0-9]*) echo "FATAL: bad size_bytes for $tile" >&2; exit 1 ;; esac
  sum_bytes=$((sum_bytes + size_bytes))
  out="$DOWNLOAD_DIR/laz/$file_name"
  if [ -s "$out" ] && digest="$(python3 -I "$TOOL" check-tile --sources "$SOURCES" --name "$file_name" --file "$out" < /dev/null)"; then
    record_sha "$file_name" "$digest"
    done_count=$((done_count + 1))
    echo "have=$done_count/$total tile=$tile"
    continue
  fi
  rm -f "$out"
  ok=0
  for attempt in $(seq 1 "$OUTER_ATTEMPTS"); do
    if [ -f "$out.part" ] && [ "$(stat -c %s "$out.part")" -gt "$size_bytes" ]; then
      rm -f "$out.part"
    fi
    if [ -f "$out.part" ] && [ "$(stat -c %s "$out.part")" = "$size_bytes" ]; then
      fetched=1
    elif curl "${CURL_COMMON[@]}" -C - --output "$out.part" "$url" < /dev/null; then
      fetched=1
    else
      fetched=0
    fi
    if [ "$fetched" = "1" ]; then
      if digest="$(python3 -I "$TOOL" check-tile --sources "$SOURCES" --name "$file_name" --file "$out.part" < /dev/null)"; then
        mv "$out.part" "$out"
        record_sha "$file_name" "$digest"
        ok=1
        break
      fi
      echo "invalid payload for $file_name; discarding partial file" >&2
      rm -f "$out.part"
    fi
    echo "retry tile=$tile attempt=$attempt" >&2
    sleep $((attempt * 15))
  done
  if [ "$ok" != "1" ]; then
    echo "FATAL: could not fetch a valid $file_name after $OUTER_ATTEMPTS attempts" >&2
    exit 1
  fi
  done_count=$((done_count + 1))
  echo "fetched=$done_count/$total tile=$tile year=$year bytes=$size_bytes points=$point_count"
done < <(tr '\t' '\037' < "$SOURCES")

[ "$sum_bytes" = "$EXPECTED_TILE_BYTES" ] || { echo "FATAL: pinned tile bytes $sum_bytes != $EXPECTED_TILE_BYTES" >&2; exit 1; }
python3 -I "$TOOL" check-all --sources "$SOURCES" --download-dir "$DOWNLOAD_DIR" | tail -n 1
du -sb "$DOWNLOAD_DIR" | awk '{print "download_bytes=" $1}'
echo "[$(date -Is)] download done dataset=$DATASET_ID"
