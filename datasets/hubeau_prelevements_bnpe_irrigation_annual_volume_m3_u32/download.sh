#!/usr/bin/env bash
# Fetch the Hub'Eau "Prelevements en eau" (BNPE) annual abstraction chronicles
# for irrigation usage (code_usage=IRR), one complete year 2008..2024 at a time,
# paged with size=5000 and a fields= projection. Network I/O is curl only;
# Python (stdlib json) only validates what curl fetched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hubeau_prelevements_bnpe_irrigation_annual_volume_m3_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
PAGE_DIR="$DOWNLOAD_DIR/chroniques"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
CHECK="$RECIPE_DIR/scripts/check_pages.py"

BASE_URL="https://hubeau.eaufrance.fr/api/v1/prelevements/chroniques"
CONDITIONS_URL="https://hubeau.eaufrance.fr/page/conditions-generales"
API_PAGE_URL="https://hubeau.eaufrance.fr/page/api-prelevements-eau"
FIELDS="code_ouvrage,annee,volume,code_usage,code_mode_obtention_volume,code_statut_instruction,code_statut_volume,code_qualification_volume,producteur_donnee"
PAGE_SIZE=5000
FIRST_YEAR=2008
LAST_YEAR=2024
UA="openzl-public-datasets-hubeau-bnpe/1.0"

# API counts for code_usage=IRR observed on 2026-12-22/23 (register retrieval
# date). The BNPE is revised as agencies re-validate declarations; a changed
# count is fatal unless ALLOW_COUNT_DRIFT=1, in which case the live count is
# accepted, recorded in retrieval_manifest.json, and still enforced page by page.
declare -A EXPECTED_COUNT=(
  [2008]=46877 [2009]=47057 [2010]=44700 [2011]=44402 [2012]=54728
  [2013]=53422 [2014]=46701 [2015]=50307 [2016]=49601 [2017]=48691
  [2018]=48231 [2019]=49033 [2020]=48033 [2021]=48509 [2022]=52273
  [2023]=51158 [2024]=50656
)

mkdir -p "$PAGE_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID years=$FIRST_YEAR-$LAST_YEAR"

fetch_small() {
  local url="$1" out="$2"
  rm -f "$out.part"
  curl --fail --silent --show-error --location --compressed \
    --retry 6 --retry-delay 5 --retry-all-errors \
    --connect-timeout 30 --max-time 180 --max-filesize 5000000 \
    --user-agent "$UA" --output "$out.part" "$url"
  mv "$out.part" "$out"
}

# Licence and provenance evidence (small HTML pages, refreshed each run).
fetch_small "$CONDITIONS_URL" "$DOWNLOAD_DIR/conditions-generales.html"
fetch_small "$API_PAGE_URL" "$DOWNLOAD_DIR/api-prelevements-eau.html"
python3 -I "$CHECK" license "$DOWNLOAD_DIR/conditions-generales.html" "$DOWNLOAD_DIR/api-prelevements-eau.html"

page_file() { printf '%s/chroniques_IRR_%s_p%03d.json' "$PAGE_DIR" "$1" "$2"; }

# fetch_page YEAR PAGE -> prints API count; reuses a cached page that validates.
fetch_page() {
  local year="$1" page="$2" out code
  out="$(page_file "$year" "$page")"
  if [ -s "$out" ] && python3 -I "$CHECK" page "$out" "$year" "$page" "$PAGE_SIZE" > /dev/null 2>&1; then
    python3 -I "$CHECK" page "$out" "$year" "$page" "$PAGE_SIZE"
    return 0
  fi
  local url="$BASE_URL?code_usage=IRR&annee=$year&size=$PAGE_SIZE&page=$page&fields=$FIELDS"
  local attempt
  for attempt in 1 2 3 4 5; do
    rm -f "$out.part"
    # Hub'Eau answers 206 Partial Content for every page that is not the whole
    # result set; both 200 and 206 are accepted, completeness is checked below.
    code="$(curl --fail --silent --show-error --location --compressed \
      --retry 8 --retry-delay 5 --retry-all-errors \
      --connect-timeout 30 --max-time 600 --max-filesize 50000000 \
      --user-agent "$UA" --write-out '%{http_code}' --output "$out.part" "$url" || true)"
    if { [ "$code" = "200" ] || [ "$code" = "206" ]; } \
      && python3 -I "$CHECK" page "$out.part" "$year" "$page" "$PAGE_SIZE" > /dev/null; then
      mv "$out.part" "$out"
      python3 -I "$CHECK" page "$out" "$year" "$page" "$PAGE_SIZE"
      return 0
    fi
    echo "warn year=$year page=$page attempt=$attempt http=$code invalid or failed; retrying" >&2
    sleep $((attempt * 10))
  done
  echo "FATAL: year=$year page=$page could not be fetched and validated" >&2
  return 1
}

fetch_year() {
  local year="$1" count pages page
  count="$(fetch_page "$year" 1)"
  pages=$(( (count + PAGE_SIZE - 1) / PAGE_SIZE ))
  for page in $(seq 2 "$pages"); do
    fetch_page "$year" "$page" > /dev/null
    sleep 0.3
  done
  # Remove stale trailing pages left by an earlier run with a larger count.
  page=$((pages + 1))
  while [ -e "$(page_file "$year" "$page")" ]; do
    rm -f "$(page_file "$year" "$page")"
    page=$((page + 1))
  done
  echo "fetched year=$year count=$count pages=$pages"
}

for year in $(seq "$FIRST_YEAR" "$LAST_YEAR"); do
  expected="${EXPECTED_COUNT[$year]}"
  if [ "${ALLOW_COUNT_DRIFT:-0}" = "1" ]; then expected=0; fi
  fetch_year "$year"
  if ! total="$(python3 -I "$CHECK" year "$PAGE_DIR" "$year" "$PAGE_SIZE" "$expected")"; then
    # Pages may straddle a register revision: refetch the whole year once.
    echo "warn year=$year failed year-level validation; refetching the year once" >&2
    rm -f "$PAGE_DIR"/chroniques_IRR_"$year"_p*.json
    fetch_year "$year"
    total="$(python3 -I "$CHECK" year "$PAGE_DIR" "$year" "$PAGE_SIZE" "$expected")"
  fi
  echo "validated year=$year rows=$total pinned=${EXPECTED_COUNT[$year]}"
done

python3 -I "$CHECK" manifest "$PAGE_DIR" "$DOWNLOAD_DIR/retrieval_manifest.json" \
  "$FIRST_YEAR" "$LAST_YEAR" "$PAGE_SIZE" "$FIELDS" "$BASE_URL"
du -sb "$DOWNLOAD_DIR" | awk '{print "download_dir_bytes=" $1}'
echo "[$(date -Is)] download done dataset=$DATASET_ID"
