#!/usr/bin/env bash
# Fetch 20 pinned BGEP upward-looking-sonar ice-draft ZIPs (one per
# mooring-year, 2003-2012, moorings A/B/C/D) and their package EMLs (CC BY 4.0
# evidence) from the NSF Arctic Data Center DataONE object API.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="arcticdata_bgep_uls_ice_draft_cm_u16"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
TABLE="$RECIPE_DIR/moorings.tsv"
HELPER="$RECIPE_DIR/scripts/uls.py"
BASE="https://arcticdata.io/metacat/d1/mn/v2/object"
UA="openzl-public-datasets-bgep-uls/1.0"
EXPECTED_ZIP_BYTES=1049629219

mkdir -p "$DL/metadata" "$DL/zips" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$HELPER" selftest

# --- listing: pinned objects must still be current with the pinned size/SHA-256
listing="$DL/metadata/solr_pinned_objects.json"
curl -fsS -L --retry 5 --retry-delay 5 --retry-all-errors --max-time 300 \
  --user-agent "$UA" -o "$listing.part" "$(python3 -I "$HELPER" listing-url --table "$TABLE")"
mv "$listing.part" "$listing"
python3 -I "$HELPER" check-listing --table "$TABLE" --listing "$listing"

sha_ok() { printf '%s  %s\n' "$1" "$2" | sha256sum --check --status; }
fsize() { wc -c < "$1" | tr -d ' '; }

# --- per mooring-year: EML (license) + ZIP ---------------------------------
total=0
count=0
sums="$DL/download_manifest.tsv"
printf 'file_name\tsha256\tbytes\n' > "$sums.tmp"
while IFS=$'\t' read -r -u 3 tag file_name object_id zip_size zip_sha256 member_name member_size \
    member_crc32 header1 expected_rows eml_doi eml_size eml_sha256 title; do
  [ "$tag" = "tag" ] && continue

  eml="$DL/metadata/eml_${eml_doi//[:\/]/_}.xml"
  if [ ! -s "$eml" ] || ! sha_ok "$eml_sha256" "$eml"; then
    rm -f "$eml.part"
    curl -fsS -L --retry 10 --retry-delay 5 --retry-all-errors --max-time 300 \
      --user-agent "$UA" -o "$eml.part" "$BASE/$eml_doi"
    mv "$eml.part" "$eml"
  fi
  [ "$(fsize "$eml")" = "$eml_size" ] || { echo "FATAL: $eml_doi size $(fsize "$eml") != $eml_size" >&2; exit 1; }
  sha_ok "$eml_sha256" "$eml" || { echo "FATAL: $eml_doi sha256 mismatch" >&2; exit 1; }
  python3 -I "$HELPER" check-eml --eml "$eml" --title "$title"

  out="$DL/zips/$file_name"
  if [ -s "$out" ] && [ "$(fsize "$out")" = "$zip_size" ] && sha_ok "$zip_sha256" "$out"; then
    echo "cache_hit $file_name"
  else
    rm -f "$out"
    part="$out.part"
    for attempt in 1 2 3 4 5; do
      have=0
      [ -f "$part" ] && have="$(fsize "$part")"
      if [ "$have" -gt "$zip_size" ]; then rm -f "$part"; have=0; fi
      [ "$have" = "$zip_size" ] && break
      echo "fetch $file_name attempt=$attempt resume_from=$have"
      curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 --connect-timeout 60 \
        --user-agent "$UA" -o "$part" "$BASE/$object_id" || sleep 10
    done
    [ -f "$part" ] && [ "$(fsize "$part")" = "$zip_size" ] || { echo "FATAL: $file_name incomplete" >&2; exit 1; }
    if ! sha_ok "$zip_sha256" "$part"; then
      rm -f "$part"
      echo "FATAL: $file_name sha256 mismatch (partial removed; rerun to refetch)" >&2
      exit 1
    fi
    mv "$part" "$out"
  fi
  # semantic check: single deflate member with pinned name/size/CRC and header
  python3 -I "$HELPER" check-zip --table "$TABLE" --tag "$tag" --zip "$out"
  printf '%s\t%s\t%s\n' "$file_name" "$zip_sha256" "$zip_size" >> "$sums.tmp"
  total=$((total + zip_size))
  count=$((count + 1))
done 3< "$TABLE"
mv "$sums.tmp" "$sums"

[ "$count" = 20 ] || { echo "FATAL: expected 20 mooring-years, got $count" >&2; exit 1; }
[ "$total" = "$EXPECTED_ZIP_BYTES" ] || { echo "FATAL: zip bytes $total != $EXPECTED_ZIP_BYTES" >&2; exit 1; }
echo "download_ok mooring_years=$count zip_bytes=$total"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
