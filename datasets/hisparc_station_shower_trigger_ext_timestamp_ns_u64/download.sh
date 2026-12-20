#!/usr/bin/env bash
# Fetch the pinned HiSPARC Event Summary Data TSVs, one per station-day
# (sources.tsv), from the public anonymous data.hisparc.nl events download
# endpoint:
#   https://data.hisparc.nl/data/<station>/events/?start=<D>+00:00:00&end=<D+1>+00:00:00&download=True
# The server builds each file on demand (no Content-Length, no resume), so
# each file (~6-8 MB) is fetched whole into a .part file with curl retries and
# a stall bound, validated (scripts/validate_download.py: CC BY-SA 4.0 license
# line, exact column header, '# Finished downloading.' trailer, 23 fields per
# row, integer timestamps inside the day, row count == pinned num_events,
# pinned size/sha256 when present), then stored gzip -n compressed as
# <station>/<date>.tsv.gz. Requests are spaced by SLEEP_BETWEEN seconds.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hisparc_station_shower_trigger_ext_timestamp_ns_u64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
VALIDATE="$RECIPE_DIR/scripts/validate_download.py"
BASE="https://data.hisparc.nl/data"
UA="openzl-public-datasets-hisparc/1.0"
SLEEP_BETWEEN="${SLEEP_BETWEEN:-2}"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$VALIDATE" inventory "$SOURCES"

# Liveness: the API index (small JSON).
curl -fsSL --retry 5 --retry-delay 5 --max-time 60 -A "$UA" -o /dev/null "https://data.hisparc.nl/api/"
echo "liveness=ok"

fetched=0
cached=0
while IFS=$'\t' read -r station date num_events bytes sha <&3; do
  [[ "$station" == "station" ]] && continue
  mkdir -p "$DOWNLOAD_DIR/$station"
  target="$DOWNLOAD_DIR/$station/$date.tsv.gz"
  if [[ -f "$target" && "${FORCE_DOWNLOAD:-0}" != "1" ]]; then
    if python3 -I "$VALIDATE" file "$SOURCES" "$station" "$date" "$target" >/dev/null; then
      cached=$((cached + 1))
      continue
    fi
    echo "cached $target failed validation; refetching"
  fi
  rm -f "$target"
  next="$(date -u -d "$date + 1 day" +%F)"
  url="$BASE/$station/events/?start=$date+00:00:00&end=$next+00:00:00&download=True"
  part="$DOWNLOAD_DIR/$station/$date.tsv.part"
  attempt=0
  while :; do
    attempt=$((attempt + 1))
    rm -f "$part"
    echo "fetch station=$station date=$date num_events=$num_events attempt=$attempt"
    if curl -fsSL --retry 5 --retry-delay 10 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 --max-filesize 100000000 \
        -A "$UA" -o "$part" "$url"; then
      if python3 -I "$VALIDATE" file "$SOURCES" "$station" "$date" "$part"; then
        break
      fi
    fi
    if (( attempt >= 4 )); then
      echo "FATAL: station=$station date=$date failed after $attempt attempts" >&2
      rm -f "$part"
      exit 1
    fi
    sleep $((SLEEP_BETWEEN * 5 * attempt))
  done
  gzip -n -6 -c "$part" > "$target.tmp"
  mv "$target.tmp" "$target"
  rm -f "$part"
  fetched=$((fetched + 1))
  sleep "$SLEEP_BETWEEN"
done 3< "$SOURCES"
echo "fetched=$fetched cached=$cached"

python3 -I "$VALIDATE" summary "$SOURCES" "$DOWNLOAD_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
