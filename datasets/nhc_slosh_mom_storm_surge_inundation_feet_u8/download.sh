#!/usr/bin/env bash
# Download the 9 pinned NOAA NHC SLOSH MOM inundation zips (high-tide '_HIGH'
# v3/v4 releases; 233,448,312 bytes total) from
# https://www.nhc.noaa.gov/gis/hazardmaps/ into $DATA_DIR/downloads/<id>/.
#
# Each zip must match its pinned Content-Length (sources.tsv) and, for the six
# zips up to 28 MB, its pinned SHA-256. Every zip is then semantically checked
# (scripts/slosh.py check-zip): all 126 pinned members (42 rasters x .tif,
# .tif.aux.xml, .tif.vat.dbf) must exist with the pinned uncompressed size and
# CRC32 (full read), every raster must be an 8-bit LZW, 128x128-tiled,
# predictor-1 TIFF with GDAL_NODATA 255, and every RAT row must carry the
# expected 1-foot-bin label. Anything else is rejected and the .part removed.
#
# Not fetched on purpose: Yucatan v3 (318,956,814 bytes; ~760 M depth cells,
# would exceed the 1 GB output cap), the CONUS US_SLOSH_MOM_Inundation_v4.zip
# (1.65 GB) and the 2018 '_HighTide' releases (PR, USVI, Hawaii, Hispaniola:
# older 2018 processing generation ('_HighTide' members; the un-dated
# PR/USVI/Hawaii/Hispaniola zips are identical copies of the *_11_2018.zip
# files), no code 100, Hispaniola adds a Category 0 raster).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nhc_slosh_mom_storm_surge_inundation_feet_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
CHECKER="$RECIPE_DIR/scripts/slosh.py"
BASE="https://www.nhc.noaa.gov/gis/hazardmaps"
EXPECTED_FILES=9
EXPECTED_BYTES=233448312
UA="openzl-public-datasets-nhc-slosh-download/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$CHECKER" selftest

# Liveness: one-byte range GET on the first pinned zip.
first_zip="$(awk -F'\t' 'NR==2{print $1}' "$SOURCES")"
code="$(curl --globoff --silent --show-error --location --range 0-0 --max-time 60 \
  --retry 5 --retry-delay 5 --user-agent "$UA" --output /dev/null --write-out '%{http_code}' "$BASE/$first_zip")"
[[ "$code" = "206" || "$code" = "200" ]] || { echo "liveness check failed http=$code url=$BASE/$first_zip" >&2; exit 1; }
echo "liveness ok http=$code"

valid_local() {  # target size sha256-or-empty
  local target="$1" size="$2" sha="$3"
  [[ -f "$target" ]] || return 1
  [[ "$(stat -c %s "$target")" = "$size" ]] || return 1
  if [[ -n "$sha" ]]; then [[ "$(sha256sum "$target" | awk '{print $1}')" = "$sha" ]] || return 1; fi
  python3 -I "$CHECKER" check-zip "$target" --recipe-dir "$RECIPE_DIR" >/dev/null || return 1
  return 0
}

fetch() {  # url target size sha256-or-empty
  local url="$1" target="$2" size="$3" sha="$4"
  local part="$target.part" ok=0 attempt got
  for attempt in 1 2 3 4 5; do
    if [[ -f "$part" ]] && (( $(stat -c %s "$part") > size )); then rm -f "$part"; fi
    if [[ ! -f "$part" || "$(stat -c %s "$part")" -lt "$size" ]]; then
      echo "fetching $url ($size bytes) attempt=$attempt resume_from=$( [[ -f "$part" ]] && stat -c %s "$part" || echo 0 )"
      curl --globoff --fail --silent --show-error --location -C - \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 --max-filesize 400000000 \
        --user-agent "$UA" --output "$part" "$url" \
        || { echo "curl failed attempt=$attempt url=$url" >&2; sleep 10; continue; }
    fi
    got="$(stat -c %s "$part")"
    if [[ "$got" != "$size" ]]; then
      echo "size mismatch $url got=$got want=$size" >&2
      (( got > size )) && rm -f "$part"
      continue
    fi
    if [[ -n "$sha" ]]; then
      got="$(sha256sum "$part" | awk '{print $1}')"
      if [[ "$got" != "$sha" ]]; then
        echo "sha256 mismatch $url got=$got want=$sha" >&2; rm -f "$part"; continue
      fi
    fi
    if ! python3 -I "$CHECKER" check-zip "$part" --recipe-dir "$RECIPE_DIR"; then
      echo "semantic check failed $url" >&2; rm -f "$part"; continue
    fi
    mv "$part" "$target"
    ok=1
    break
  done
  (( ok == 1 )) || { echo "giving up on $url" >&2; exit 1; }
}

count=0
bytes=0
fetched=0
# Every sources.tsv row must have exactly 8 non-empty fields: bash `read` with
# IFS=$'\t' collapses consecutive tabs (tab is IFS whitespace), so an empty
# field would shift the columns. Unpinned SHA-256 is written as '-'.
awk -F'\t' 'NF != 8 { print "sources.tsv line " NR ": " NF " fields (want 8)"; bad=1 }
  { for (i = 1; i <= NF; i++) if ($i == "") { print "sources.tsv line " NR ": empty field " i; bad=1 } }
  END { exit bad }' "$SOURCES" >&2 || { echo "malformed sources.tsv" >&2; exit 1; }
while IFS=$'\t' read -r zip_file size sha basin_key basin_name release last_modified categories; do
  [[ "$zip_file" != "zip_file" ]] || continue
  [[ "$sha" != "-" ]] || sha=""
  [[ -z "$sha" || "$sha" =~ ^[0-9a-f]{64}$ ]] || { echo "bad sha256 field for $zip_file: $sha" >&2; exit 1; }
  [[ "$size" =~ ^[0-9]+$ ]] || { echo "bad size field for $zip_file: $size" >&2; exit 1; }
  target="$DOWNLOAD_DIR/$zip_file"
  if valid_local "$target" "$size" "$sha"; then
    echo "already present and valid: $zip_file"
  else
    rm -f "$target"
    fetch "$BASE/$zip_file" "$target" "$size" "$sha"
    fetched=$((fetched + 1))
  fi
  [[ -n "$sha" ]] || sha="$(sha256sum "$target" | awk '{print $1}')"
  count=$((count + 1))
  bytes=$((bytes + size))
  echo "ok $zip_file basin=$basin_key release=$release categories=$categories size=$size sha256=$sha"
done < "$SOURCES"

[[ "$count" = "$EXPECTED_FILES" ]] || { echo "unexpected file count $count (want $EXPECTED_FILES)" >&2; exit 1; }
[[ "$bytes" = "$EXPECTED_BYTES" ]] || { echo "unexpected byte total $bytes (want $EXPECTED_BYTES)" >&2; exit 1; }
stray="$(find "$DOWNLOAD_DIR" -type f ! -name '*.zip' | wc -l)"
[[ "$stray" = "0" ]] || { echo "unexpected extra files in $DOWNLOAD_DIR" >&2; exit 1; }
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$bytes fetched_this_run=$fetched"
