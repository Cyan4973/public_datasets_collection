#!/usr/bin/env bash
# Fetch the pinned station-year ERDDAP tabledap CSV responses (time, Water_Level_LAT)
# of the Irish National Tide Gauge Network, plus the dataset info page (license evidence).
# Each response is validated (header, timestamps, 1 mm lattice, pinned count) before
# it is accepted; HTML/error bodies and short responses are rejected and retried.
set -euo pipefail

DATASET_ID="marine_ie_intgn_tide_gauge_water_level_mm_i16"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PLAN="$RECIPE_DIR/scripts/station_years.tsv"
TOOL="$RECIPE_DIR/scripts/intgn_build.py"
mkdir -p "$DL" "$LOG_DIR"
RUN_TS="$(date -u +%Y%m%dT%H%M%SZ)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -u -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

BASE="https://erddap.marine.ie/erddap"
CURL_OPTS=(-fsS -L --retry 5 --retry-delay 15 --connect-timeout 60 --speed-limit 1024 --speed-time 300)

# 1. Dataset metadata: license and variable attributes (small).
INFO="$DL/erddap_info_IrishNationalTideGaugeNetwork.csv"
curl "${CURL_OPTS[@]}" --max-time 300 -o "$INFO.part" "$BASE/info/IrishNationalTideGaugeNetwork/index.csv"
grep -q 'attribute,NC_GLOBAL,license,String,Creative Commons Attribution 4.0 (https://creativecommons.org/licenses/by/4.0/)' "$INFO.part" \
  || { echo "license attribute changed or missing"; exit 1; }
grep -q 'attribute,Water_Level_LAT,resolution,String,1 mm' "$INFO.part" || { echo "Water_Level_LAT resolution changed"; exit 1; }
grep -q 'attribute,Water_Level_LAT,units,String,metres' "$INFO.part" || { echo "Water_Level_LAT units changed"; exit 1; }
grep -q 'attribute,Water_Level_LAT,_FillValue,float,-9999.0' "$INFO.part" || { echo "Water_Level_LAT fill changed"; exit 1; }
mv "$INFO.part" "$INFO"
echo "info ok: CC BY 4.0, 1 mm resolution, metres, fill -9999"

urlenc() { python3 -I -c 'import sys, urllib.parse; print(urllib.parse.quote(sys.argv[1], safe=""))' "$1"; }

# 2. One tabledap query per pinned station-year.
# Stale partial responses (e.g. rejected payloads of station-years later removed
# from the plan) are never part of the collection.
find "$DL" -name '*.csv.part' -type f -delete
failures=0
total=0
while IFS=$'\t' read -r year station slug pinned <&3; do
  [ "$year" = "year" ] && continue
  total=$((total + 1))
  out="$DL/$year/$slug.csv"
  mkdir -p "$DL/$year"
  if [ -s "$out" ] && python3 -I "$TOOL" validate "$out" "$year" "$pinned" >/dev/null 2>&1; then
    echo "skip (valid) $year $station"
    continue
  fi
  next=$((year + 1))
  q="time,Water_Level_LAT&station_id=$(urlenc "\"$station\"")&time$(urlenc '>=')${year}-01-01T00%3A00%3A00Z&time$(urlenc '<')${next}-01-01T00%3A00%3A00Z"
  url="$BASE/tabledap/IrishNationalTideGaugeNetwork.csv?$q"
  ok=0
  for attempt in 1 2 3 4; do
    rm -f "$out.part"
    if curl "${CURL_OPTS[@]}" -o "$out.part" "$url"; then
      if msg=$(python3 -I "$TOOL" validate "$out.part" "$year" "$pinned" 2>&1); then
        mv "$out.part" "$out"
        echo "ok $year $station bytes=$(stat -c %s "$out") $msg"
        ok=1
        break
      fi
      echo "invalid payload attempt=$attempt $year $station: $msg"
    else
      echo "curl failed attempt=$attempt $year $station"
    fi
    sleep $((attempt * 30))
  done
  if [ "$ok" != 1 ]; then
    echo "FAILED $year $station url=$url"
    failures=$((failures + 1))
  fi
  sleep 2
done 3< "$PLAN"

( cd "$DL" && find . -name '*.csv' -type f | LC_ALL=C sort | xargs sha256sum ) > "$DL/collection_checksums.sha256"
bytes=$(find "$DL" -name '*.csv' -type f -printf '%s\n' | awk '{s+=$1} END {print s+0}')
echo "station_years=$total failures=$failures csv_bytes=$bytes"
if [ "$failures" -ne 0 ]; then
  echo "[$(date -u -Is)] download incomplete"
  exit 1
fi
echo "[$(date -u -Is)] download done dataset=$DATASET_ID"
