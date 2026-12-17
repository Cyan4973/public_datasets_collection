#!/usr/bin/env bash
# Fetch the 35 pinned IGRA2 period-of-record station zips (stations.tsv;
# 1,667,055,362 bytes per the 2026-12-12 data-por listing) from NOAA NCEI into
# $DATA_DIR/downloads/<id>/.  Resumable (.part + curl -C -), stall-bounded
# (no --max-time), each zip semantically validated (member name, header line,
# level record, CRC of the whole member) before it is kept.
#
# The data-por zips are regenerated daily by NCEI, so whole-file checksums
# cannot be pinned; the SHA-256 and server Last-Modified of what was fetched
# are recorded in downloads/<id>/download_manifest.tsv, and the build keeps only
# soundings dated <= 2025-12-31, which verify.sh checks against pins.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ncei_igra2_radiosonde_temperature_profile_i16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
STATIONS="$RECIPE_DIR/stations.tsv"
CHECK="$RECIPE_DIR/scripts/igra_check.py"
BASE_URL="https://www.ncei.noaa.gov/data/integrated-global-radiosonde-archive/access/data-por"
EXPECTED_STATIONS=35
EXPECTED_LISTING_BYTES=1667055362
UA="openzl-public-datasets-igra2-download/1.0"
MAX_ATTEMPTS=3

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

n_st=$(($(wc -l < "$STATIONS") - 1))
n_bytes=$(awk -F'\t' 'NR>1{s+=$9}END{printf "%d", s}' "$STATIONS")
[[ "$n_st" == "$EXPECTED_STATIONS" && "$n_bytes" == "$EXPECTED_LISTING_BYTES" ]] || {
  echo "stations.tsv changed: stations=$n_st listing_bytes=$n_bytes" >&2; exit 1; }

# Liveness: one-byte range GET on the first station zip.
first_sid=$(awk -F'\t' 'NR==2{print $1}' "$STATIONS")
curl --fail --silent --show-error --location --range 0-0 --max-time 60 \
  --user-agent "$UA" --output /dev/null "$BASE_URL/$first_sid-data.txt.zip"
echo "liveness ok station=$first_sid"

fetch_one() {
  local sid="$1" min_bytes="$2"
  local url="$BASE_URL/$sid-data.txt.zip"
  local final="$DOWNLOAD_DIR/$sid-data.txt.zip"
  local part="$final.part"
  if [[ -f "$final" ]] && python3 -I "$CHECK" quick "$sid" "$final" "$min_bytes"; then
    echo "skip $sid (already present and valid)"
    return 0
  fi
  rm -f "$final"
  local attempt
  for attempt in $(seq 1 "$MAX_ATTEMPTS"); do
    echo "[$(date -Is)] fetch $sid attempt=$attempt"
    if ! curl --fail --location --silent --show-error --continue-at - --remote-time \
        --retry 10 --retry-delay 5 --retry-all-errors --connect-timeout 30 \
        --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" --output "$part" "$url"; then
      echo "curl failed for $sid (attempt $attempt)"
      # A complete .part makes the resume request fail with 416; accept it
      # only if it validates, otherwise restart from scratch.
      if [[ -f "$part" ]] && python3 -I "$CHECK" full "$sid" "$part" "$min_bytes"; then
        mv -f "$part" "$final"
        return 0
      fi
      rm -f "$part"
      sleep $((attempt * 15))
      continue
    fi
    if python3 -I "$CHECK" full "$sid" "$part" "$min_bytes"; then
      mv -f "$part" "$final"
      return 0
    fi
    # Invalid payload (e.g. a resumed .part spanning a daily regeneration).
    echo "validation failed for $sid; discarding and refetching"
    rm -f "$part"
    sleep $((attempt * 15))
  done
  echo "giving up on $sid after $MAX_ATTEMPTS attempts" >&2
  return 1
}

failed=0
while IFS=$'\t' read -r sid _lat _lon _elev _name _zone _y0 _y1 listing_size _mtime; do
  [[ "$sid" == "station_id" ]] && continue
  min_bytes=$((listing_size * 95 / 100))
  fetch_one "$sid" "$min_bytes" < /dev/null || failed=$((failed + 1))
done < "$STATIONS"
[[ "$failed" -eq 0 ]] || { echo "$failed station(s) failed" >&2; exit 1; }

# Record what was fetched (sizes, sha256, server Last-Modified via --remote-time).
{
  printf 'station_id\tsize_bytes\tsha256\tlast_modified_utc\n'
  while IFS=$'\t' read -r sid _rest; do
    [[ "$sid" == "station_id" ]] && continue
    f="$DOWNLOAD_DIR/$sid-data.txt.zip"
    printf '%s\t%s\t%s\t%s\n' "$sid" "$(stat -c %s "$f")" \
      "$(sha256sum "$f" | cut -d' ' -f1)" "$(date -u -r "$f" +%Y-%m-%dT%H:%M:%SZ)"
  done < "$STATIONS"
} > "$DOWNLOAD_DIR/download_manifest.tsv"
total=$(awk -F'\t' 'NR>1{s+=$2}END{printf "%d", s}' "$DOWNLOAD_DIR/download_manifest.tsv")
echo "downloaded stations=$EXPECTED_STATIONS total_bytes=$total"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
