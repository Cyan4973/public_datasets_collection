#!/usr/bin/env bash
# Fetch the HM Land Registry Price Paid Data yearly files pp-2006.csv ..
# pp-2025.csv (20 files, ~3.29 GB as of the 2026-11-27 republication) and
# validate each one structurally.
#
# The yearly files are republished monthly (S3 Last-Modified moves), so no
# hard sha256 pin is enforced: each file is checked against the Content-Length
# and ETag announced at download time, then fully parsed (16 fields per row, a
# {GUID} in column 0, integer prices, transfer dates inside the file's year).
# The observed size, ETag, Last-Modified and sha256 of every file are logged
# and written to downloads/<id>/observed_resources.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hmlr_ppd_residential_sale_price_gbp_u32"
# Canonical host linked from gov.uk; it 301-redirects to prod1.publicdata...
BASE_URL="${PPD_BASE_URL:-http://prod.publicdata.landregistry.gov.uk.s3-website-eu-west-1.amazonaws.com}"
FIRST_YEAR=2006
LAST_YEAR=2025
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID years=$FIRST_YEAR-$LAST_YEAR base=$BASE_URL"

# Liveness: one-byte range GET (follows the 301).
curl --fail --silent --show-error --location --max-time 60 --range 0-0 \
  --output /dev/null "$BASE_URL/pp-$LAST_YEAR.csv"

head_field() {  # head_field <headers-file> <lowercase-name> -> value from the last response block
  tr -d '\r' < "$1" | awk -v k="$2" 'BEGIN{IGNORECASE=1} tolower($1)==k":" {sub(/^[^:]*:[ ]*/,""); v=$0} END{print v}'
}

for year in $(seq "$FIRST_YEAR" "$LAST_YEAR"); do
  name="pp-$year.csv"
  url="$BASE_URL/$name"
  dest="$DOWNLOAD_DIR/$name"
  marker="$DOWNLOAD_DIR/.$name.validated"
  if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then rm -f "$dest" "$dest.part" "$dest.part.etag" "$marker"; fi
  if [ -s "$dest" ] && [ -s "$marker" ] && [ "$(cut -f2 "$marker")" = "$(wc -c < "$dest" | tr -d ' ')" ]; then
    echo "cache_hit $name $(cat "$marker")"
    continue
  fi
  if [ ! -s "$dest" ]; then
    hdr="$DOWNLOAD_DIR/.$name.headers"
    curl --fail --silent --show-error --location --head --max-time 60 \
      --retry 5 --retry-delay 5 --retry-all-errors --output /dev/null --dump-header "$hdr" "$url"
    etag="$(head_field "$hdr" etag)"
    length="$(head_field "$hdr" content-length)"
    lastmod="$(head_field "$hdr" last-modified)"
    rm -f "$hdr"
    case "$length" in ''|*[!0-9]*) echo "FATAL: no Content-Length for $url" >&2; exit 1 ;; esac
    # A partial file from an older upstream version must not be resumed.
    if [ -s "$dest.part" ] && [ "$(cat "$dest.part.etag" 2>/dev/null)" != "$etag" ]; then
      echo "upstream ETag changed for $name; discarding partial file"
      rm -f "$dest.part"
    fi
    printf '%s' "$etag" > "$dest.part.etag"
    echo "downloading $name expected_bytes=$length etag=$etag last_modified=$lastmod"
    curl --fail --location --continue-at - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --silent --show-error \
      --output "$dest.part" "$url"
    got="$(wc -c < "$dest.part" | tr -d ' ')"
    if [ "$got" != "$length" ]; then
      echo "FATAL: $name size $got != announced Content-Length $length" >&2
      exit 1
    fi
    mv "$dest.part" "$dest"
    rm -f "$dest.part.etag"
    printf '%s\t%s\n' "$etag" "$lastmod" > "$DOWNLOAD_DIR/.$name.etag"
  fi
  if ! python3 -I "$RECIPE_DIR/scripts/ppd.py" validate --file "$dest" --year "$year"; then
    # Keep the bad payload aside for inspection; a re-run fetches afresh.
    mv -f "$dest" "$dest.rejected"
    rm -f "$DOWNLOAD_DIR/.$name.etag"
    echo "FATAL: $name failed structural validation (moved to $name.rejected)" >&2
    exit 1
  fi
  size="$(wc -c < "$dest" | tr -d ' ')"
  sha="$(sha256sum "$dest" | cut -d' ' -f1)"
  meta="$(cat "$DOWNLOAD_DIR/.$name.etag" 2>/dev/null || printf 'unknown\tunknown')"
  printf '%s\t%s\t%s\t%s\n' "$name" "$size" "$sha" "$meta" > "$marker"
  echo "observed $(cat "$marker")"
done

{
  printf 'file\tsize_bytes\tsha256\tetag\tlast_modified\n'
  for year in $(seq "$FIRST_YEAR" "$LAST_YEAR"); do cat "$DOWNLOAD_DIR/.pp-$year.csv.validated"; done
} > "$DOWNLOAD_DIR/observed_resources.tsv"
total="$(awk -F'\t' 'NR>1{s+=$2} END{print s}' "$DOWNLOAD_DIR/observed_resources.tsv")"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$((LAST_YEAR - FIRST_YEAR + 1)) bytes=$total"
