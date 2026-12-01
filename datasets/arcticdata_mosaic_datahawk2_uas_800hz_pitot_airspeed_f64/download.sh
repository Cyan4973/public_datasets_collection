#!/usr/bin/env bash
# Fetch, for 40 pinned MOSAiC DataHawk2 A1 flight files (Arctic Data Center,
# doi:10.18739/A2DR2P96F, CC0), only the 16 KB NetCDF-3 header prefix and the
# contiguous big-endian Airspeed_Pitot byte span, via HTTP range requests.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="arcticdata_mosaic_datahawk2_uas_800hz_pitot_airspeed_f64"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
FLIGHTS="$RECIPE_DIR/flights.tsv"
HELPER="$RECIPE_DIR/scripts/datahawk_pitot.py"
BASE="https://arcticdata.io/metacat/d1/mn/v2"
EML_URL="$BASE/object/doi:10.18739/A2DR2P96F"
EML_SHA256="d090a6aa5ac86997f85992ca74cf6520b9fee3ee8a49188226d0b1e47fe52e40"
EML_BYTES=5379705
LISTING_URL="$BASE/query/solr/?q=resourceMap:%22resource_map_doi:10.18739/A2DR2P96F%22&fl=id,fileName,size,checksum&rows=500&wt=json"
HEADER_BYTES=16384
UA="openzl-public-datasets-datahawk2-pitot/1.0"

mkdir -p "$DL/metadata" "$DL/headers" "$DL/pitot_be" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/cdf3.py"

# --- package metadata (license evidence) and listing -------------------------
eml="$DL/metadata/eml_doi_10.18739_A2DR2P96F.xml"
if [ ! -s "$eml" ] || ! printf '%s  %s\n' "$EML_SHA256" "$eml" | sha256sum --check --status; then
  rm -f "$eml.part"
  curl -fL --retry 10 --retry-delay 5 --retry-all-errors --speed-limit 1024 --speed-time 120 \
    --connect-timeout 60 --user-agent "$UA" -o "$eml.part" "$EML_URL"
  mv "$eml.part" "$eml"
fi
[ "$(wc -c < "$eml" | tr -d ' ')" = "$EML_BYTES" ] || { echo "FATAL: EML size mismatch" >&2; exit 1; }
printf '%s  %s\n' "$EML_SHA256" "$eml" | sha256sum --check --status || { echo "FATAL: EML sha256 mismatch" >&2; exit 1; }
python3 -I "$HELPER" check-eml --eml "$eml"

listing="$DL/metadata/solr_listing_A2DR2P96F.json"
curl -fsS -L --retry 5 --retry-delay 5 --retry-all-errors --max-time 300 \
  --user-agent "$UA" -o "$listing.part" "$LISTING_URL"
mv "$listing.part" "$listing"
python3 -I "$HELPER" check-listing --flights "$FLIGHTS" --listing "$listing"

# --- resumable exact byte-range fetch ----------------------------------------
# fetch_range <url> <begin> <nbytes> <out>
# curl cannot combine --range with --continue-at, so resume is manual: each
# attempt requests the remaining range, requires HTTP 206 with a matching
# Content-Range start, and appends whatever valid prefix arrived.
fetch_range() {
  local url="$1" begin="$2" nbytes="$3" out="$4"
  local part="$out.part" chunk="$out.chunk" hdr="$out.hdr"
  if [ -s "$out" ] && [ "$(wc -c < "$out" | tr -d ' ')" = "$nbytes" ]; then
    echo "cache_hit $(basename "$out")"
    return 0
  fi
  rm -f "$out"
  local attempt have start end code
  for attempt in $(seq 1 15); do
    have=0
    [ -f "$part" ] && have="$(wc -c < "$part" | tr -d ' ')"
    if [ "$have" -gt "$nbytes" ]; then rm -f "$part"; have=0; fi
    [ "$have" = "$nbytes" ] && break
    start=$((begin + have))
    end=$((begin + nbytes - 1))
    rm -f "$chunk" "$hdr"
    code="$(curl -sS -L --retry 5 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --connect-timeout 60 \
      --user-agent "$UA" -r "$start-$end" -D "$hdr" -o "$chunk" -w '%{http_code}' "$url")" || true
    if [ "$code" = "206" ] && grep -qiE "^content-range: bytes $start-$end/" "$hdr"; then
      [ -s "$chunk" ] && cat "$chunk" >> "$part"
    else
      echo "attempt=$attempt range=$start-$end http=$code (no usable data)" >&2
      sleep 5
    fi
  done
  rm -f "$chunk" "$hdr"
  have=0
  [ -f "$part" ] && have="$(wc -c < "$part" | tr -d ' ')"
  if [ "$have" != "$nbytes" ]; then
    echo "FATAL: $(basename "$out") got $have of $nbytes bytes" >&2
    exit 1
  fi
  mv "$part" "$out"
}

# --- per-flight header prefix + Airspeed_Pitot span ---------------------------
sums="$DL/download_manifest.tsv"
printf 'file_name\tspan_sha256\tspan_bytes\n' > "$sums.tmp"
total=0
count=0
while IFS=$'\t' read -r -u 3 file_name object_id file_size file_md5 pitot_begin pitot_nbytes value_count; do
  [ "$file_name" = "file_name" ] && continue
  stem="${file_name%.nc}"
  url="$BASE/object/$object_id"
  fetch_range "$url" 0 "$HEADER_BYTES" "$DL/headers/$stem.header16k.bin"
  python3 -I "$HELPER" check-flight --flights "$FLIGHTS" --downloads "$DL" --file-name "$file_name" --header-only
  fetch_range "$url" "$pitot_begin" "$pitot_nbytes" "$DL/pitot_be/$stem.Airspeed_Pitot.be_f64.bin"
  python3 -I "$HELPER" check-flight --flights "$FLIGHTS" --downloads "$DL" --file-name "$file_name"
  printf '%s\t%s\t%s\n' "$file_name" \
    "$(sha256sum "$DL/pitot_be/$stem.Airspeed_Pitot.be_f64.bin" | cut -d' ' -f1)" "$pitot_nbytes" >> "$sums.tmp"
  total=$((total + pitot_nbytes))
  count=$((count + 1))
done 3< "$FLIGHTS"
mv "$sums.tmp" "$sums"

[ "$count" = 40 ] || { echo "FATAL: expected 40 flights, processed $count" >&2; exit 1; }
[ "$total" = 434839160 ] || { echo "FATAL: pitot span total $total != 434839160" >&2; exit 1; }
echo "download_ok flights=$count pitot_span_bytes=$total"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
