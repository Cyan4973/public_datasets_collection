#!/usr/bin/env bash
# Fetch one gzip JSON body per operating day 2023-01-01 .. 2024-12-31 (731 days)
# from the Digitraffic per-date trains API, validate each payload semantically
# (gzip, non-empty JSON list, every train's departureDate equals the requested
# date, integer trainNumber, timeTableRows list, at least one Commuter or
# Long-distance train), then write a per-day size/sha256 table.
#
# The API is live JSON without ETag; past days can be revised slightly. If the
# recipe carries a pinned sources.tsv, drift is reported as a WARNING only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="digitraffic_rata_passenger_stop_delay_seconds_i16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
API="https://rata.digitraffic.fi/api/v1/trains"
UA="openzl-public-datasets-collection/1.0"
PY="$RECIPE_DIR/scripts/rata_delay.py"
MIN_TOTAL_GZ_BYTES=300000000
MAX_TOTAL_GZ_BYTES=1500000000

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

fetched=0
cached=0
while read -r day; do
  target="$DOWNLOAD_DIR/trains-$day.json.gz"
  if [[ -s "$target" ]]; then
    cached=$((cached + 1))
    continue
  fi
  part="$target.part"
  ok=0
  for attempt in 1 2 3 4; do
    rm -f "$part"
    # No --compressed: keep the gzip body exactly as served (about 0.75 MB/day
    # instead of about 17 MB/day inflated).
    if curl --globoff --fail --location --silent --show-error \
         --retry 10 --retry-delay 5 --retry-all-errors \
         --speed-limit 1024 --speed-time 120 --max-filesize 30000000 \
         --user-agent "$UA" --header "Digitraffic-User: $UA" \
         --header "Accept-Encoding: gzip" \
         --output "$part" "$API/$day"; then
      if row="$(python3 -I "$PY" validate --file "$part" --date "$day")"; then
        mv "$part" "$target"
        echo "fetched $row"
        ok=1
        break
      fi
    fi
    echo "attempt $attempt failed for $day; retrying after backoff" >&2
    sleep $((attempt * 15))
  done
  rm -f "$part"
  if [[ "$ok" != 1 ]]; then
    echo "giving up on $day" >&2
    exit 1
  fi
  fetched=$((fetched + 1))
  sleep 1   # about one request per second, as requested by the provider's fair-use guidance
done < <(python3 -I "$PY" dates)

echo "[$(date -Is)] fetched=$fetched cached=$cached; validating all days"
python3 -I "$PY" check-download --data-root "$DATA_ROOT" \
  --out "$DOWNLOAD_DIR/day_manifest.tsv" --delete-bad

total="$(awk -F'\t' 'NR>1 {s+=$2} END {print s+0}' "$DOWNLOAD_DIR/day_manifest.tsv")"
days="$(awk 'NR>1' "$DOWNLOAD_DIR/day_manifest.tsv" | wc -l)"
[[ "$days" = 731 ]] || { echo "expected 731 days, got $days" >&2; exit 1; }
if (( total < MIN_TOTAL_GZ_BYTES || total > MAX_TOTAL_GZ_BYTES )); then
  echo "implausible total gzip bytes $total" >&2
  exit 1
fi

if [[ -f "$RECIPE_DIR/sources.tsv" ]]; then
  python3 -I "$PY" compare-sources --pinned "$RECIPE_DIR/sources.tsv" \
    --current "$DOWNLOAD_DIR/day_manifest.tsv"
fi

echo "[$(date -Is)] download done dataset=$DATASET_ID days=$days gz_bytes=$total"
