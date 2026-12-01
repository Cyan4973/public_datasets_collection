#!/usr/bin/env bash
# Fetch the 1,197 pinned Pierre Auger Open Data (release 3) SD-1500 vertical
# event JSON files listed in events.tsv, one paced GET per event, then
# semantically validate every file (size, schema, identity, 768-bin traces).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="auger_opendata_sd1500_wcd_pmt_traces_f32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
EVENT_DIR="$DOWNLOAD_DIR/events"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE_URL="https://opendata.auger.org/releases/3/data/dataSD1500"
UA="openzl-public-datasets-auger-sd1500/1.0"
EXPECTED_EVENTS=1197
EXPECTED_BYTES=449763710
PACE_SECONDS="${AUGER_PACE_SECONDS:-0.25}"

mkdir -p "$EVENT_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# Liveness / license-page sanity check (small): the portal must still declare CC BY-SA 4.0.
license_page="$DOWNLOAD_DIR/opendata_index.html"
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
  --max-time 120 --max-filesize 5000000 --user-agent "$UA" \
  --output "$license_page.part" "https://opendata.auger.org/"
mv "$license_page.part" "$license_page"
if ! tr -s ' \n\t' ' ' < "$license_page" | grep -q 'CC BY-SA 4.0'; then
  echo "FATAL: opendata.auger.org no longer states the CC BY-SA 4.0 license" >&2
  exit 1
fi
grep -q '10.5281/zenodo.10488964' "$license_page" || {
  echo "FATAL: release-3 DOI 10.5281/zenodo.10488964 not found on the portal index" >&2
  exit 1
}
echo "license_check=ok CC BY-SA 4.0, DOI 10.5281/zenodo.10488964"

count=0
fetched=0
planned_bytes=0
while IFS=$'\t' read -r evid content_length etag last_modified; do
  [[ "$evid" != "evid" ]] || continue
  count=$((count + 1))
  planned_bytes=$((planned_bytes + content_length))
  target="$EVENT_DIR/Auger_${evid}.json"
  if [[ -s "$target" && "$(stat -c %s "$target")" = "$content_length" ]]; then
    continue
  fi
  rm -f "$target"
  url="$BASE_URL/Auger_${evid}.json"
  attempt=0
  while :; do
    attempt=$((attempt + 1))
    if curl --fail --silent --show-error --location \
        --retry 6 --retry-delay 5 --retry-all-errors \
        --connect-timeout 30 --max-time 600 --speed-limit 1024 --speed-time 120 \
        --max-filesize 5000000 --user-agent "$UA" \
        --output "$target.part" "$url"; then
      actual="$(stat -c %s "$target.part")"
      if [[ "$actual" = "$content_length" ]]; then
        mv "$target.part" "$target"
        break
      fi
      echo "size mismatch evid=$evid expected=$content_length actual=$actual (attempt $attempt)" >&2
    fi
    rm -f "$target.part"
    if (( attempt >= 3 )); then
      echo "FATAL: could not fetch evid=$evid with the pinned size $content_length" >&2
      exit 1
    fi
    sleep 10
  done
  fetched=$((fetched + 1))
  if (( fetched % 50 == 0 )); then
    echo "[$(date -Is)] fetched=$fetched listed=$count"
  fi
  sleep "$PACE_SECONDS"
done < "$RECIPE_DIR/events.tsv"

[[ "$count" = "$EXPECTED_EVENTS" ]] || { echo "FATAL: events.tsv lists $count events, expected $EXPECTED_EVENTS" >&2; exit 1; }
[[ "$planned_bytes" = "$EXPECTED_BYTES" ]] || { echo "FATAL: pinned bytes $planned_bytes != $EXPECTED_BYTES" >&2; exit 1; }
echo "fetch_done newly_fetched=$fetched events=$count planned_bytes=$planned_bytes"

python3 -I "$RECIPE_DIR/scripts/auger_traces.py" validate \
  --recipe-dir "$RECIPE_DIR" --download-dir "$DOWNLOAD_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
