#!/usr/bin/env bash
# Download the 114 pinned ONS CPI/RPI local price-quote files (5 yearly zips
# 2010-2014, 8 quarterly CSVs 2015-2016, the 2017-03..11 nested zip, 12 monthly
# zips 2017-12..2018-11, 88 monthly CSVs 2018-12 and 2019-08..2026-11 without
# 2025-04) listed in sources.tsv, plus the 2024 CPI classification framework CSV
# (item-id -> COICOP evidence) and the dataset page (licence evidence).
#
# - Paths were scraped from the dataset page's file?uri= links on 2026-12-20
#   (names are irregular, so they are never templated).  The live page is
#   re-fetched first: it must still carry the OGL v3.0 JSON-LD licence and link
#   every pinned path, otherwise the run aborts.
# - Pins are the SHA-1 of each file, which ONS serves as its ETag.  Each file
#   is fetched sequentially (2 s pause) into <file>.part and must pass
#   ons_quotes.py validate: not HTML (ONS answers unknown files with an HTML
#   "Page not found"; a Cloudflare challenge also fails here, clearly, and is
#   never bypassed), ZIP magic + CRC test for zips, first line starting with
#   QUOTE_DATE for CSVs, and SHA-1 equal to the pin.  The ONS file endpoint
#   ignores Range requests, so a failed transfer restarts the file from zero
#   (files are 1-45 MB); stall-based abort, no --max-time.
# - Re-runs skip files that already validate.  sizes + sha256 of all files are
#   written to downloads/<id>/SHA256SUMS and downloads/<id>/sizes.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="ons_cpi_local_price_quotes_consumables_pence_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
FILE_DIR="$DOWNLOAD_DIR/files"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
TOOL="$RECIPE_DIR/scripts/ons_quotes.py"
SOURCES="$RECIPE_DIR/sources.tsv"
PAGE_URL="https://www.ons.gov.uk/economy/inflationandpriceindices/datasets/consumerpriceindicescpiandretailpricesindexrpiitemindicesandpricequotes"
FILE_BASE="https://www.ons.gov.uk/file?uri=/economy/inflationandpriceindices/datasets/consumerpriceindicescpiandretailpricesindexrpiitemindicesandpricequotes/"
FRAMEWORK_PATH="cpi2024classificationframework/upload-cpiclassificationframework2024cpiclassificationframework2024.csv"
FRAMEWORK_SHA1="e5bd3ef7a773ac824f5de4c9ee6d4dad6beb4da8"
UA="openzl-public-datasets-ons-price-quotes/1.0"

mkdir -p "$FILE_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# 1. Dataset page: licence evidence and pinned-link check.
curl --fail --silent --show-error --location --retry 5 --retry-delay 10 --max-time 180 \
  --max-filesize 20000000 --user-agent "$UA" --output "$DOWNLOAD_DIR/dataset_page.html.part" "$PAGE_URL"
python3 -I "$TOOL" check-page --page "$DOWNLOAD_DIR/dataset_page.html.part" --sources "$SOURCES"
mv "$DOWNLOAD_DIR/dataset_page.html.part" "$DOWNLOAD_DIR/dataset_page.html"

fetch() {
  # fetch <path> <kind> <sha1>
  local path="$1" kind="$2" sha1="$3"
  local name final part out attempt
  name="${path##*/}"
  final="$FILE_DIR/$name"
  if [ -f "$final" ]; then
    if python3 -I "$TOOL" validate --file "$final" --kind "$kind" --sha1 "$sha1" > /dev/null 2>&1; then
      return 0
    fi
    echo "cached $name failed validation; re-fetching"
    rm -f "$final"
  fi
  part="$final.part"
  for attempt in 1 2 3 4 5 6; do
    rm -f "$part"
    if curl --fail --silent --show-error --location --retry 5 --retry-delay 10 --retry-connrefused \
        --speed-limit 1024 --speed-time 120 --user-agent "$UA" --output "$part" "$FILE_BASE$path"; then
      if out="$(python3 -I "$TOOL" validate --file "$part" --kind "$kind" --sha1 "$sha1" 2>&1)"; then
        mv "$part" "$final"
        echo "$out"
        fetched=$((fetched + 1))
        sleep 2
        return 0
      fi
      echo "$out"
      if grep -q "HTML page" <<< "$out"; then
        mv -f "$part" "$final.rejected"
        echo "FATAL: $path returned HTML (missing file or Cloudflare challenge); body kept as $final.rejected" >&2
        exit 1
      fi
    fi
    echo "attempt $attempt failed for $name; sleeping"
    sleep $((attempt * 15))
  done
  [ -f "$part" ] && mv -f "$part" "$final.rejected"
  echo "FATAL: could not fetch a valid $FILE_BASE$path" >&2
  exit 1
}

# 2. Classification framework (item-id prefix -> COICOP evidence).
fetched=0
fetch "$FRAMEWORK_PATH" framework "$FRAMEWORK_SHA1"

# 3. Price-quote files.
n=0
while IFS=$'\t' read -r -u 3 first last kind path sha1; do
  [ "$first" = "first_month" ] && continue
  [ -n "$path" ] || continue
  n=$((n + 1))
  fetch "$path" "$kind" "$sha1"
  echo "[$n/114] ${path##*/} ($first..$last) ok"
done 3< "$SOURCES"

if [ "$n" -ne 114 ]; then
  echo "FATAL: expected 114 pinned price-quote files, sources.tsv lists $n" >&2
  exit 1
fi
count="$(find "$FILE_DIR" -maxdepth 1 -type f ! -name '*.part' ! -name '*.rejected' | wc -l)"
if [ "$count" -ne 115 ]; then
  echo "FATAL: expected 115 files (114 quote files + framework) in $FILE_DIR, found $count" >&2
  exit 1
fi
( cd "$FILE_DIR" && find . -maxdepth 1 -type f ! -name '*.part' ! -name '*.rejected' -printf '%f\n' | LC_ALL=C sort | xargs sha256sum > ../SHA256SUMS )
( cd "$FILE_DIR" && find . -maxdepth 1 -type f ! -name '*.part' ! -name '*.rejected' -printf '%f\t%s\n' | LC_ALL=C sort > ../sizes.tsv )
echo "files=$count fetched_this_run=$fetched total_bytes=$(awk -F'\t' '{s+=$2} END{print s}' "$DOWNLOAD_DIR/sizes.tsv")"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
