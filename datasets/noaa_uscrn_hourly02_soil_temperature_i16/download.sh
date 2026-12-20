#!/usr/bin/env bash
# Download the frozen NOAA USCRN hourly02 all-years snapshot zip
# (CRNH0203202307310650.zip, 755,726,569 bytes) plus HEADERS.txt / readme.txt,
# and validate them semantically (column layout, size, central-directory
# SHA-256, CRC32 of every entry, 38-field fixed-width lines).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="noaa_uscrn_hourly02_soil_temperature_i16"
BASE_URL="https://www.ncei.noaa.gov/pub/data/uscrn/products/hourly02"
ZIP_NAME="CRNH0203202307310650.zip"
ZIP_URL="$BASE_URL/snapshots/$ZIP_NAME"
ZIP_SIZE=755726569
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-uscrn-download/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# --- product documentation (small; pinned by SHA-256) -----------------------
declare -A DOC_SHA=(
  [HEADERS.txt]=7a321027feb186ed49bead2d4315081270b9a2b8f03adaac9905f545fe4cc7a1
  [readme.txt]=ec43838cecb299d4987af825a62804b4fe1119e9f3cc280528bbee0c5eb17e9c
)
for doc in HEADERS.txt readme.txt; do
  rm -f "$DOWNLOAD_DIR/$doc.part"
  curl --globoff --fail --silent --show-error --location --retry 5 --retry-delay 5 \
    --retry-all-errors --max-time 120 --user-agent "$UA" \
    --output "$DOWNLOAD_DIR/$doc.part" "$BASE_URL/$doc"
  mv "$DOWNLOAD_DIR/$doc.part" "$DOWNLOAD_DIR/$doc"
  got="$(sha256sum "$DOWNLOAD_DIR/$doc" | awk '{print $1}')"
  if [[ "$got" != "${DOC_SHA[$doc]}" ]]; then
    echo "note: $doc SHA-256 changed upstream ($got); relying on the semantic checks below"
  fi
done
header_line="$(sed -n 2p "$DOWNLOAD_DIR/HEADERS.txt" | tr -s ' ' | sed 's/ *$//')"
expected_header="WBANNO UTC_DATE UTC_TIME LST_DATE LST_TIME CRX_VN LONGITUDE LATITUDE T_CALC T_HR_AVG T_MAX T_MIN P_CALC SOLARAD SOLARAD_FLAG SOLARAD_MAX SOLARAD_MAX_FLAG SOLARAD_MIN SOLARAD_MIN_FLAG SUR_TEMP_TYPE SUR_TEMP SUR_TEMP_FLAG SUR_TEMP_MAX SUR_TEMP_MAX_FLAG SUR_TEMP_MIN SUR_TEMP_MIN_FLAG RH_HR_AVG RH_HR_AVG_FLAG SOIL_MOISTURE_5 SOIL_MOISTURE_10 SOIL_MOISTURE_20 SOIL_MOISTURE_50 SOIL_MOISTURE_100 SOIL_TEMP_5 SOIL_TEMP_10 SOIL_TEMP_20 SOIL_TEMP_50 SOIL_TEMP_100"
[[ "$header_line" = "$expected_header" ]] || {
  echo "HEADERS.txt column layout changed: '$header_line'" >&2
  exit 1
}
grep -q "35   SOIL_TEMP_10  \[7 chars\]  cols 213 -- 219" "$DOWNLOAD_DIR/readme.txt" || {
  echo "readme.txt no longer documents SOIL_TEMP_10 at cols 213-219" >&2; exit 1; }
grep -q "38   SOIL_TEMP_100  \[7 chars\]  cols 237 -- 243" "$DOWNLOAD_DIR/readme.txt" || {
  echo "readme.txt no longer documents SOIL_TEMP_100 at cols 237-243" >&2; exit 1; }
grep -q -- "-9999.0 for 7-character fields" "$DOWNLOAD_DIR/readme.txt" || {
  echo "readme.txt no longer documents the -9999.0 missing sentinel" >&2; exit 1; }
echo "documentation ok: 38-column hourly02 layout, SOIL_TEMP_10 cols 213-219, SOIL_TEMP_100 cols 237-243, -9999.0 missing"

# --- snapshot zip (resumable, stall-bounded, no hard max-time) ---------------
target="$DOWNLOAD_DIR/$ZIP_NAME"
if [[ -f "$target" && "$(stat -c %s "$target")" = "$ZIP_SIZE" ]]; then
  echo "cache_hit file=$ZIP_NAME bytes=$ZIP_SIZE"
else
  rm -f "$target"
  if [[ -f "$target.part" && "$(stat -c %s "$target.part")" -gt "$ZIP_SIZE" ]]; then
    echo "discarding oversized partial"
    rm -f "$target.part"
  fi
  # Liveness: one-byte range GET.
  curl --globoff --fail --silent --show-error --location --max-time 60 --retry 5 \
    --retry-delay 5 --retry-all-errors --range 0-0 --user-agent "$UA" \
    --output /dev/null "$ZIP_URL"
  if [[ ! -f "$target.part" || "$(stat -c %s "$target.part")" != "$ZIP_SIZE" ]]; then
    echo "fetch $ZIP_URL bytes=$ZIP_SIZE"
    curl --globoff --fail --silent --show-error --location \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --continue-at - --user-agent "$UA" --output "$target.part" "$ZIP_URL"
  fi
  actual="$(stat -c %s "$target.part")"
  if [[ "$actual" != "$ZIP_SIZE" ]]; then
    echo "size mismatch: expected $ZIP_SIZE got $actual" >&2
    exit 1
  fi
  mv "$target.part" "$target"
fi

python3 -I "$RECIPE_DIR/scripts/uscrn_soil.py" check-zip \
  --repo-root "$REPO_ROOT" --data-dir "$DATA_DIR" || {
  echo "snapshot zip failed validation; removing it" >&2
  rm -f "$target"
  exit 1
}
echo "[$(date -Is)] download done dataset=$DATASET_ID"
