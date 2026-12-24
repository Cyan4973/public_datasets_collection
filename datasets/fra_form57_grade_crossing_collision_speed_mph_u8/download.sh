#!/usr/bin/env bash
# Fetch the per-incident collision speed columns of the FRA Highway-Rail Grade
# Crossing Incident Data (Form FRA F 6180.57), data.transportation.gov Socrata
# view 7wn6-i5b9 (licenseId PUBLIC_DOMAIN, publisher Federal Railroad
# Administration), one SODA CSV query per report year 1975..2025.
#
# rows.csv bulk export answers HTTP 410, so each year is fetched as ONE
# /resource/ CSV query ($where=year='YYYY', $order=date,reportkey,:id,
# $limit=50000; the largest year has ~13.6k rows, so no $offset paging is
# needed and the script fails if a year ever reaches the limit).
# Only 11 columns are requested (ids/date for ordering and dedupe, the two
# speeds and the estimated/recorded code); no narrative, names or ages.
#
# The table is live (FRA revises rows), so it cannot be sha256-pinned in
# advance. Instead each run pins a snapshot:
#   - per year, server count(*) for that year is taken before and after the
#     fetch; the CSV row count must equal both (else refetch, 3 attempts);
#   - the census-wide $group=year table + total count(*) are taken at the
#     start and end of a pass; every kept year's row count must equal the end
#     table (else those years are refetched, up to 3 passes), and the group
#     sum must equal count(*);
#   - per-year size/sha256/counts and a combined sha256 are written to
#     downloads/<id>/snapshot.tsv and snapshot.json, and compared (non-fatal)
#     against the authoring-time counts in scripts/authoring_counts.tsv.
# 2026 is excluded: it is a partial year at authoring time (2026-12-23).
set -euo pipefail
shopt -s inherit_errexit

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="fra_form57_grade_crossing_collision_speed_mph_u8"
HOST="https://data.transportation.gov"
VIEW_URL="$HOST/api/views/7wn6-i5b9.json"
CSV_URL="$HOST/resource/7wn6-i5b9.csv"
JSON_URL="$HOST/resource/7wn6-i5b9.json"
FIRST_YEAR=1975
LAST_YEAR=2025
LIMIT=50000
SELECT="year,date,reportkey,railroadcode,incidentnumber,hour,minute,gradecrossingid,trainspeed,estimatedrecordedspeedcode,estimatedvehiclespeed"
MAX_ATTEMPTS=3
MAX_PASSES=3
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
YEARS_DIR="$DOWNLOAD_DIR/years"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY="python3 -I $RECIPE_DIR/scripts/fra57.py"

mkdir -p "$YEARS_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID years=$FIRST_YEAR-$LAST_YEAR"

UA="openzl-public-datasets-collection (recipe $DATASET_ID)"
CURL_SMALL=(curl --fail --silent --show-error --location --max-time 600
  --retry 10 --retry-delay 5 --retry-all-errors -H "User-Agent: $UA")
# Year CSVs (<= ~1.5 MB each): stall-based limits, no hard --max-time.
CURL_DATA=(curl --fail --silent --show-error --location
  --retry 10 --retry-delay 5 --retry-all-errors
  --speed-limit 1024 --speed-time 120 --connect-timeout 60 -H "User-Agent: $UA")

if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
  rm -rf "${YEARS_DIR:?}"; mkdir -p "$YEARS_DIR"
fi

fetch_view() {  # fetch_view <out> -> prints rowsUpdatedAt
  "${CURL_SMALL[@]}" --output "$1.part" "$VIEW_URL"
  mv "$1.part" "$1"
  $PY check-view --file "$1"
}

count_where() {  # count_where <where-or-empty> <tmpfile> -> prints n
  if [ -n "$1" ]; then
    "${CURL_SMALL[@]}" --get --output "$2" "$JSON_URL" \
      --data-urlencode "\$select=count(*) as n" --data-urlencode "\$where=$1"
  else
    "${CURL_SMALL[@]}" --get --output "$2" "$JSON_URL" --data-urlencode "\$select=count(*) as n"
  fi
  $PY parse-count --file "$2"
}

fetch_groups() {  # fetch_groups <tag> -> writes year_groups.<tag>.{json,tsv}, prints "year n" for kept years
  local total
  total="$(count_where "" "$DOWNLOAD_DIR/.count_total.json")"
  "${CURL_SMALL[@]}" --get --output "$DOWNLOAD_DIR/year_groups.$1.json" "$JSON_URL" \
    --data-urlencode "\$select=year as y, count(*) as n" \
    --data-urlencode "\$group=year" \
    --data-urlencode "\$limit=1000"
  echo "$total" > "$DOWNLOAD_DIR/count_total.$1.txt"
  $PY parse-groups --file "$DOWNLOAD_DIR/year_groups.$1.json" --total "$total" --out "$DOWNLOAD_DIR/year_groups.$1.tsv"
}

fetch_year() {  # fetch_year <year>
  local y="$1" f="$YEARS_DIR/$1.csv" ok=0 attempt
  for attempt in $(seq 1 "$MAX_ATTEMPTS"); do
    rm -f "$f" "$f.part" "$YEARS_DIR/$y.meta.json"
    local fetched_utc rua nb na res rows ne nv sha
    fetched_utc="$(date -u -Is)"
    rua="$(fetch_view "$DOWNLOAD_DIR/.view.json")"
    nb="$(count_where "year='$y'" "$DOWNLOAD_DIR/.count_year.json")"
    "${CURL_DATA[@]}" --get --output "$f.part" "$CSV_URL" \
      --data-urlencode "\$select=$SELECT" \
      --data-urlencode "\$where=year='$y'" \
      --data-urlencode "\$order=date,reportkey,:id" \
      --data-urlencode "\$limit=$LIMIT"
    res="$($PY validate-year --file "$f.part" --year "$y" --limit "$LIMIT")"
    read -r rows ne nv <<<"$res"
    na="$(count_where "year='$y'" "$DOWNLOAD_DIR/.count_year.json")"
    if [ "$rows" = "$nb" ] && [ "$rows" = "$na" ]; then
      mv "$f.part" "$f"
      sha="$($PY year-meta --file "$f" --year "$y" --rows "$rows" --n-e "$ne" --n-v "$nv" \
        --count-before "$nb" --count-after "$na" --rua "$rua" --fetched-utc "$fetched_utc" \
        --out "$YEARS_DIR/$y.meta.json")"
      echo "year=$y rows=$rows train_e_nonnull=$ne vehicle_nonnull=$nv bytes=$(stat -c %s "$f") sha256=$sha"
      ok=1; break
    fi
    echo "year=$y attempt=$attempt rows=$rows but server count before=$nb after=$na; refetching"
    rm -f "$f.part"
    sleep 20
  done
  rm -f "$DOWNLOAD_DIR/.view.json" "$DOWNLOAD_DIR/.count_year.json"
  if [ "$ok" != "1" ]; then
    echo "FATAL: year $y: fetched rows never matched server count after $MAX_ATTEMPTS attempts" >&2
    exit 1
  fi
}

RUA_START="$(fetch_view "$DOWNLOAD_DIR/view_metadata.json")"
echo "view 7wn6-i5b9 licenseId=PUBLIC_DOMAIN publisher=FRA rowsUpdatedAt=$RUA_START ($(date -u -d "@$RUA_START" -Is))"

consistent=0
for pass in $(seq 1 "$MAX_PASSES"); do
  fetch_groups start > "$DOWNLOAD_DIR/.groups_start.txt"
  while read -r y n <&3; do
    meta="$YEARS_DIR/$y.meta.json"
    if [ -s "$meta" ] && [ -s "$YEARS_DIR/$y.csv" ]; then
      have="$(python3 -I -c 'import json,sys; print(json.load(open(sys.argv[1]))["rows"])' "$meta")"
      if [ "$have" = "$n" ]; then
        echo "cache_hit year=$y rows=$have"
        continue
      fi
      echo "year=$y cached rows=$have but server now has $n; refetching"
    fi
    fetch_year "$y"
  done 3< "$DOWNLOAD_DIR/.groups_start.txt"
  fetch_groups end > "$DOWNLOAD_DIR/.groups_end.txt"
  bad=""
  while read -r y n <&3; do
    have="$(python3 -I -c 'import json,sys; print(json.load(open(sys.argv[1]))["rows"])' "$YEARS_DIR/$y.meta.json")"
    if [ "$have" != "$n" ]; then
      echo "pass=$pass year=$y fetched rows=$have but end group count=$n (table refreshed mid-run)"
      bad="$bad $y"
    fi
  done 3< "$DOWNLOAD_DIR/.groups_end.txt"
  if [ -z "$bad" ]; then consistent=1; break; fi
  for y in $bad; do rm -f "$YEARS_DIR/$y.csv" "$YEARS_DIR/$y.meta.json"; done
  echo "pass=$pass refetching years:$bad"
done
rm -f "$DOWNLOAD_DIR/.groups_start.txt" "$DOWNLOAD_DIR/.groups_end.txt" "$DOWNLOAD_DIR/.count_total.json"
if [ "$consistent" != "1" ]; then
  echo "FATAL: per-year rows never matched the year group table after $MAX_PASSES passes" >&2
  exit 1
fi
echo "year group table at end of fetch (kept 1975-2025, excluded others):"
cat "$DOWNLOAD_DIR/year_groups.end.tsv"

RUA_END="$(fetch_view "$DOWNLOAD_DIR/view_metadata.json")"
$PY snapshot --downloads "$DOWNLOAD_DIR" --rua-start "$RUA_START" --rua-end "$RUA_END" \
  --total "$(cat "$DOWNLOAD_DIR/count_total.end.txt")"
echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
