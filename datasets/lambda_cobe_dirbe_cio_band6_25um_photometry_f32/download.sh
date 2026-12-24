#!/usr/bin/env bash
# Download the 55 pinned COBE/DIRBE CIO Pass 3B daily FITS files (every 5th
# day of the publisher's 285-file list, minus the two days in excluded.tsv
# whose Band 6 column is entirely publisher sentinels) plus provenance/rights
# pages, and
# validate each FITS file's schema, size, row count and Phot06 column.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="lambda_cobe_dirbe_cio_band6_25um_photometry_f32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

UA="openzl-public-datasets-dirbe-cio/1.0"

fetch_small() {
  local target="$1" url="$2" needle="$3"
  if [[ ! -s "$target" || "${FORCE_DOWNLOAD:-0}" == "1" ]]; then
    curl --globoff -fsSL --retry 10 --retry-delay 5 --connect-timeout 30 --max-time 300 \
      --user-agent "$UA" -o "$target.part" "$url"
    mv "$target.part" "$target"
  fi
  if ! grep -qF -- "$needle" "$target"; then
    echo "ERROR: $(basename "$target") lacks expected text: $needle" >&2
    exit 1
  fi
  echo "ok page $(basename "$target") bytes=$(stat -c %s "$target")"
}

fetch_small "$DOWNLOAD_DIR/dirbe_cio_data_curl.sh" \
  "https://lambda.gsfc.nasa.gov/product/cobe/dirbe_cio_data_curl.sh" "DIRBE_CIO_P3B_90264.FITS"
fetch_small "$DOWNLOAD_DIR/dirbe_cio_data_get.html" \
  "https://lambda.gsfc.nasa.gov/product/cobe/dirbe_cio_data_get.html" "Calibrated Individual Observations (CIO), Pass 3B"
fetch_small "$DOWNLOAD_DIR/lambda_contact.html" \
  "https://lambda.gsfc.nasa.gov/contact/" "There is no cost involved in the use of LAMBDA"
fetch_small "$DOWNLOAD_DIR/nasa_images_and_media.html" \
  "https://www.nasa.gov/nasa-brand-center/images-and-media/" "making data available to everyone"

# Every selected file must be listed by the publisher's own bulk script.
listed="$(grep -c 'DIRBE_CIO_P3B_[0-9]\{5\}\.FITS https' "$DOWNLOAD_DIR/dirbe_cio_data_curl.sh" || true)"
[[ "$listed" == "285" ]] || { echo "ERROR: publisher list has $listed files, expected 285" >&2; exit 1; }

# Days excluded because their Phot06 column holds no valid value (see
# excluded.tsv) must not be selected; remove any copy left by an earlier run.
while IFS=$'\t' read -r filename _rest; do
  [[ "$filename" == "filename" ]] && continue
  if grep -qF "$filename" "$RECIPE_DIR/selection.tsv"; then
    echo "ERROR: excluded $filename is also in selection.tsv" >&2; exit 1
  fi
  rm -f "$DOWNLOAD_DIR/$filename" "$DOWNLOAD_DIR/$filename.part"
done < "$RECIPE_DIR/excluded.tsv"

count=0
while IFS=$'\t' read -r filename yyddd size_bytes naxis2 url; do
  [[ "$filename" == "filename" ]] && continue
  grep -qF "$url" "$DOWNLOAD_DIR/dirbe_cio_data_curl.sh" || { echo "ERROR: $filename not in publisher list" >&2; exit 1; }
  target="$DOWNLOAD_DIR/$filename"
  if [[ -f "$target" && "$(stat -c %s "$target")" == "$size_bytes" ]]; then
    echo "reuse $filename"
  else
    part="$target.part"
    if [[ -f "$part" && "$(stat -c %s "$part")" -gt "$size_bytes" ]]; then rm -f "$part"; fi
    [[ -f "$part" && "$(stat -c %s "$part")" == "$size_bytes" ]] || curl --globoff -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --connect-timeout 30 \
      --max-filesize 60000000 --user-agent "$UA" -sS -o "$part" "$url"
    got="$(stat -c %s "$part")"
    if [[ "$got" != "$size_bytes" ]]; then
      echo "ERROR: $filename size $got != pinned $size_bytes" >&2
      exit 1
    fi
    mv "$part" "$target"
  fi
  python3 -I "$RECIPE_DIR/scripts/dirbe_cio.py" check --file "$target" \
    --expected-size "$size_bytes" --yyddd "$yyddd" --naxis2 "$naxis2"
  count=$((count + 1))
  sleep 1
done < "$RECIPE_DIR/selection.tsv"

[[ "$count" == "55" ]] || { echo "ERROR: validated $count files, expected 55" >&2; exit 1; }
( cd "$DOWNLOAD_DIR" && awk -F'\t' 'NR>1{print $1}' "$RECIPE_DIR/selection.tsv" | xargs sha256sum > "$LOG_DIR/source_sha256.txt" )
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count"
