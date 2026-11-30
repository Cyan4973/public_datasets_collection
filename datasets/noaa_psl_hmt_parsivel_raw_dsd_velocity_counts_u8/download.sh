#!/usr/bin/env bash
# Fetch the pinned NOAA PSL HMT-West OTT Parsivel raw hourly telegram zips
# (stations ata, bbd, blu; Nov 2007 - Jan 2008) listed in sources.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="noaa_psl_hmt_parsivel_raw_dsd_velocity_counts_u8"
SOURCES="$RECIPE_DIR/sources.tsv"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DISCLAIMER_URL="https://psl.noaa.gov/disclaimer/"
UA="openzl-public-datasets-parsivel/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# License evidence: PSL data disclaimer (public domain statement).
curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --retry-all-errors \
  --max-time 120 --max-filesize 2000000 -A "$UA" -o "$DOWNLOAD_DIR/psl_disclaimer.html.part" "$DISCLAIMER_URL"
mv "$DOWNLOAD_DIR/psl_disclaimer.html.part" "$DOWNLOAD_DIR/psl_disclaimer.html"
if ! tr -s ' \n\t' ' ' < "$DOWNLOAD_DIR/psl_disclaimer.html" | grep -q 'information on government servers are in the public domain'; then
  echo "FATAL: PSL disclaimer no longer contains the public-domain statement" >&2
  exit 1
fi
echo "license_statement=ok url=$DISCLAIMER_URL"

# The PSL server answers each request slowly (10-20 s latency), so missing
# files are fetched with 8 parallel curl workers; sizes and checksums are then
# validated in one sequential pass.
fetch_one() {
  local url="$1" dest="$2" size="$3"
  mkdir -p "$(dirname "$dest")"
  curl --fail --silent --show-error --location --continue-at - \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 \
    -A "$UA" -o "$dest.part" "$url" || { echo "FAIL fetch $url" >&2; return 1; }
  local actual
  actual="$(stat -c %s "$dest.part")"
  if [ "$actual" != "$size" ]; then
    echo "FAIL size $url actual=$actual pinned=$size" >&2
    rm -f "$dest.part"
    return 1
  fi
  mv "$dest.part" "$dest"
}
export -f fetch_one
export UA

todo="$LOG_DIR/download.todo.$RUN_TS"
: > "$todo"
n=0; total=0
while IFS=$'\t' read -r station year doy file url size lastmod sha; do
  [ "$station" = "station" ] && continue
  n=$((n + 1)); total=$((total + size))
  dest="$DOWNLOAD_DIR/$station/$year/$file"
  if [ -f "$dest" ] && [ "$(stat -c %s "$dest")" = "$size" ]; then
    continue
  fi
  rm -f "$dest"
  printf '%s\t%s\t%s\n' "$url" "$dest" "$size" >> "$todo"
done < "$SOURCES"
fetched="$(wc -l < "$todo")"
echo "pinned_files=$n pinned_bytes=$total to_fetch=$fetched"
if [ "$fetched" -gt 0 ]; then
  tr '\t' '\n' < "$todo" | xargs -d '\n' -n 3 -P 8 bash -c 'fetch_one "$1" "$2" "$3"' _ || {
    echo "FATAL: some files failed to download; re-run to resume" >&2
    exit 1
  }
fi
rm -f "$todo"

while IFS=$'\t' read -r station year doy file url size lastmod sha; do
  [ "$station" = "station" ] && continue
  dest="$DOWNLOAD_DIR/$station/$year/$file"
  if [ ! -f "$dest" ] || [ "$(stat -c %s "$dest")" != "$size" ]; then
    echo "FATAL: $file missing or size != pinned $size" >&2
    exit 1
  fi
  if [ "${sha:--}" != "-" ]; then
    echo "$sha  $dest" | sha256sum --check --status || { echo "FATAL: sha256 mismatch for $file" >&2; exit 1; }
  fi
done < "$SOURCES"
echo "files_validated=$n bytes=$total"

# Semantic validation: one member <stem>.txt per zip, CRC ok, Parsivel header
# whose date/hour matches the file name, one serial number per station.
python3 -I "$RECIPE_DIR/scripts/parsivel.py" check-zips --sources "$SOURCES" --downloads "$DOWNLOAD_DIR"

( cd "$DOWNLOAD_DIR" && tail -n +2 "$SOURCES" | awk -F'\t' '{print $1"/"$2"/"$4}' | xargs sha256sum > SHA256SUMS )
echo "sha256sums=$(wc -l < "$DOWNLOAD_DIR/SHA256SUMS") path=$DOWNLOAD_DIR/SHA256SUMS"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
