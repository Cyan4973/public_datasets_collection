#!/usr/bin/env bash
# Fetch the pinned JPL GIM IONEX_final daily files (JPLGddd0.yyI.gz, years
# 2014, 2019, 2023) plus the JPL iono_daily README and the IGS terms of use.
# Every file is size-checked against sources.tsv (and SHA-256 when pinned),
# then fully decoded and validated by scripts/ionex.py check-downloads.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="jpl_gim_ionex_final_vtec_maps_i16"
DOWNLOAD_DIR="$REPO_ROOT/$DATA_DIR/downloads/$DATASET_ID"
IONEX_DIR="$DOWNLOAD_DIR/ionex"
LOG_DIR="$REPO_ROOT/$DATA_DIR/logs/$DATASET_ID"
UA="openzl-public-datasets-jpl-gim-ionex/1.0"
README_URL="https://sideshow.jpl.nasa.gov/pub/iono_daily/README.txt"
TERMS_URL="https://igs.org/wp-content/uploads/2020/09/IGS-Data-and-Product-Disclaimer-and-Terms-of-Use-200805.pdf"
TERMS_SHA256="7b4e253c24073af930c38ac65b30ae5208850c4a5681a0e2c6bbf388e72f8226"
EXPECTED_FILES=1095
EXPECTED_BYTES=133028339

mkdir -p "$IONEX_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

fetch() {
  # resumable, stall-bounded fetch into .part, then rename
  local url="$1" out="$2"
  curl --globoff --fail --silent --show-error --location --continue-at - \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 \
    --user-agent "$UA" --output "$out.part" "$url"
  mv "$out.part" "$out"
}

# --- documentation / license evidence
if [[ ! -s "$DOWNLOAD_DIR/README.txt" ]]; then
  fetch "$README_URL" "$DOWNLOAD_DIR/README.txt"
fi
for needle in "IONEX_final/" "JPLG* files" "2.5 deg lat, 5.0 deg long resolution" \
              "Shell height 450km" "2 TECU bias added" "Same as jplg* files at CDDIS archive"; do
  grep -qF "$needle" "$DOWNLOAD_DIR/README.txt" || {
    echo "FATAL: JPL iono_daily README lacks expected text: $needle" >&2; exit 1; }
done
echo "readme_ok sha256=$(sha256sum "$DOWNLOAD_DIR/README.txt" | awk '{print $1}')"

if [[ ! -s "$DOWNLOAD_DIR/igs_terms_of_use_200805.pdf" ]]; then
  fetch "$TERMS_URL" "$DOWNLOAD_DIR/igs_terms_of_use_200805.pdf"
fi
printf '%s  %s\n' "$TERMS_SHA256" "$DOWNLOAD_DIR/igs_terms_of_use_200805.pdf" | sha256sum --check --status || {
  echo "FATAL: IGS terms PDF SHA-256 mismatch" >&2; exit 1; }
echo "igs_terms_ok sha256=$TERMS_SHA256"

# --- pinned IONEX files
count=0; bytes=0; fetched=0
while IFS=$'\t' read -r year filename size_bytes last_modified etag url sha256; do
  [[ "$year" != "year" ]] || continue
  [[ "$filename" =~ ^JPLG[0-9]{3}0\.[0-9]{2}I\.gz$ ]] || {
    echo "FATAL: non-JPLG file name in sources.tsv: $filename" >&2; exit 1; }
  target="$IONEX_DIR/$filename"
  if [[ -s "$target" && "$(stat -c %s "$target")" = "$size_bytes" ]]; then
    :
  else
    rm -f "$target"
    fetch "$url" "$target"
    fetched=$((fetched + 1))
  fi
  actual="$(stat -c %s "$target")"
  if [[ "$actual" != "$size_bytes" ]]; then
    echo "FATAL: size mismatch $filename expected=$size_bytes actual=$actual (upstream reprocessed?)" >&2
    exit 1
  fi
  if [[ -n "${sha256:-}" ]]; then
    printf '%s  %s\n' "$sha256" "$target" | sha256sum --check --status || {
      echo "FATAL: SHA-256 mismatch $filename" >&2; exit 1; }
  fi
  gzip -t "$target" || { echo "FATAL: corrupt gzip $filename" >&2; exit 1; }
  count=$((count + 1)); bytes=$((bytes + actual))
  if (( count % 100 == 0 )); then echo "progress files=$count bytes=$bytes fetched=$fetched"; fi
done < "$RECIPE_DIR/sources.tsv"

[[ "$count" = "$EXPECTED_FILES" ]] || { echo "FATAL: file count $count != $EXPECTED_FILES" >&2; exit 1; }
[[ "$bytes" = "$EXPECTED_BYTES" ]] || { echo "FATAL: byte total $bytes != $EXPECTED_BYTES" >&2; exit 1; }
echo "transfer_ok files=$count bytes=$bytes fetched_this_run=$fetched"

# --- semantic validation: IONEX header + complete TEC MAP structure for every file
python3 -I "$RECIPE_DIR/scripts/ionex.py" check-downloads \
  --repo-root "$REPO_ROOT" --data-dir "$DATA_DIR" --sources "$RECIPE_DIR/sources.tsv"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
