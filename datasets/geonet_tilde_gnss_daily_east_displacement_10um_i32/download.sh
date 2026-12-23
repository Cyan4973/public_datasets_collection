#!/usr/bin/env bash
# Download the pinned GeoNet Tilde GNSS daily east-displacement CSVs, one GET
# per station in stations.tsv (Accept: text/csv, fixed window
# 2000-01-01..2026-12-01), paced at ~1 request/s, and validate each payload:
#   - HTTP success, not a JSON/HTML/plain-text error body, non-empty CSV;
#   - exact byte size == pinned Content-Length (stations.tsv, from discover.sh);
#   - sha256 and row count == pinned values when stations.tsv carries them;
#   - exact header, every row gnss/<STA>/displacement/nil/1d/east, valueUnit m,
#     dates strictly increasing inside the window, values on the 1e-5 m lattice
#     and inside int32 (scripts/geonet_gnss.py check).
# Any failure deletes the payload and fails the run: a GeoNet reprocessing is
# detected and never silently mixed with cached files of an older vintage.
# On success, downloads/<id>/vintage.tsv records size, sha256 and rows of every
# CSV.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="geonet_tilde_gnss_daily_east_displacement_10um_i32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
CSV_DIR="$DOWNLOAD_DIR/csv"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
STATIONS="$RECIPE_DIR/stations.tsv"
TOOL="$RECIPE_DIR/scripts/geonet_gnss.py"
UA="openzl-public-datasets-geonet-tilde-gnss/1.0"
PACE_SECONDS="${PACE_SECONDS:-1}"

mkdir -p "$CSV_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

expected_files="$(awk 'NR>1' "$STATIONS" | wc -l)"
expected_bytes="$(awk -F'\t' 'NR>1{s+=$5} END{print s}' "$STATIONS")"
echo "pinned stations=$expected_files bytes=$expected_bytes"

first_url="$(awk -F'\t' 'NR==2{print $8}' "$STATIONS")"
live="$(curl --silent --show-error --location --range 0-0 --max-time 120 -H 'Accept: text/csv' \
  --user-agent "$UA" --output /dev/null --write-out '%{http_code}' "$first_url" || true)"
if [ "$live" != "206" ] && [ "$live" != "200" ]; then
  echo "FATAL: liveness check failed for $first_url (HTTP $live)" >&2
  exit 1
fi
echo "liveness=ok http=$live url=$first_url"

file_size() { stat -c %s "$1" 2>/dev/null || echo 0; }

# validate <path> <station> <size> <sha256|''> <rows|''>  -> prints "rows sha256" on success
validate() {
  local path="$1" st="$2" size="$3" sha="$4" rows="$5" actual got out
  actual="$(file_size "$path")"
  if [ "$actual" != "$size" ]; then
    echo "size mismatch: $st expected=$size actual=$actual (GeoNet reprocessed or extended? rerun discover.sh)" >&2
    return 1
  fi
  got="$(sha256sum "$path" | awk '{print $1}')"
  if [ -n "$sha" ] && [ "$got" != "$sha" ]; then
    echo "sha256 mismatch: $st expected=$sha actual=$got (GeoNet reprocessed? rerun discover.sh)" >&2
    return 1
  fi
  out="$(python3 -I "$TOOL" check --path "$path" --station "$st" --expect-rows "$rows")" || return 1
  echo "$out" >&2
  printf '%s %s\n' "$(printf '%s' "$out" | sed -n 's/.* rows=\([0-9]*\) .*/\1/p')" "$got"
}

VINTAGE_TMP="$DOWNLOAD_DIR/vintage.tsv.part"
printf 'station\tsize_bytes\tsha256\trows\n' > "$VINTAGE_TMP"
count=0
bytes=0
# Tabs are IFS whitespace in bash (consecutive tabs merge, so empty sha256/rows
# columns would shift the url); read through a non-whitespace separator.
while IFS=$'\037' read -r st rc first last clen sha rows url; do
  [ "$st" != "station" ] || continue
  if [ "$url" != "https://tilde.geonet.org.nz/v4/data/gnss/$st/displacement/-/1d/east/2000-01-01/2026-12-01" ]; then
    echo "FATAL: unexpected url for $st: $url" >&2
    exit 1
  fi
  target="$CSV_DIR/$st.csv"
  if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
    rm -f "$target"
  fi
  res=""
  if [ -s "$target" ]; then
    if res="$(validate "$target" "$st" "$clen" "$sha" "$rows")"; then
      echo "cache_hit $st bytes=$clen"
    else
      echo "FATAL: cached $target no longer matches the pin; remove it deliberately or rerun discover.sh" >&2
      exit 1
    fi
  else
    part="$target.part"
    ok=0
    for attempt in 1 2 3 4 5; do
      rm -f "$part"
      echo "fetch $st expected_bytes=$clen attempt=$attempt"
      if curl --fail --location --silent --show-error \
          --retry 10 --retry-delay 5 --retry-all-errors --speed-limit 1024 --speed-time 120 \
          --user-agent "$UA" -H 'Accept: text/csv' --output "$part" "$url"; then
        if [ "$(file_size "$part")" = "$clen" ]; then ok=1; break; fi
        echo "warn: $st got $(file_size "$part") bytes, expected $clen" >&2
      fi
      sleep $((attempt * 10))
    done
    if [ "$ok" != 1 ] || ! res="$(validate "$part" "$st" "$clen" "$sha" "$rows")"; then
      rm -f "$part"
      echo "FATAL: download/validation failed for $st ($url)" >&2
      exit 1
    fi
    mv "$part" "$target"
    sleep "$PACE_SECONDS"
  fi
  printf '%s\t%s\t%s\t%s\n' "$st" "$clen" "${res#* }" "${res%% *}" >> "$VINTAGE_TMP"
  count=$((count + 1))
  bytes=$((bytes + clen))
done < <(tr '\t' '\037' < "$STATIONS")

if [ "$count" != "$expected_files" ] || [ "$bytes" != "$expected_bytes" ]; then
  echo "FATAL: expected $expected_files files / $expected_bytes bytes, got $count / $bytes" >&2
  exit 1
fi
mv "$VINTAGE_TMP" "$DOWNLOAD_DIR/vintage.tsv"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$bytes vintage=$DOWNLOAD_DIR/vintage.tsv"
