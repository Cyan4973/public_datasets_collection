#!/usr/bin/env bash
# Fetch the complete published history (dateTime < 2026-12-01) of one logged
# groundwater measure through the synchronous readings.csv endpoint with the
# projection dateTime,value,quality, keeping each raw gzip body as served.
#
# First try: the whole history in one request (no mineq-date). The API
# gateway answers 502/504 after ~120 s on slow queries; then the date window
# is split in half (mineq-date inclusive, max-date exclusive; the open first
# window becomes [1900-01-01, hi)) recursively, down to 4 days. Other
# failures (transport errors, other HTTP codes, invalid payloads) retry the
# same window up to 4 times. The API is dynamic, so every window is fetched
# whole (no byte-range resume); a measure is complete when DONE.json exists.
# Usage: fetch_one.sh <readings_dir> <notation>
# HTTP 403/429 (publisher throttling or block) is never retried: it writes
# $STOP_FLAG, and every later measure of the run is deferred.
# Exit: 0 complete, 1 failed, 3 skipped (run deadline passed or throttled).
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
EA="$SCRIPT_DIR/ea.py"
RDIR="$1"
N="$2"
API="https://environment.data.gov.uk/hydrology/id/measures"
CUTOFF="2026-12-01"
LIMIT=2000000
PROJ="dateTime,value,quality"
UA="openzl-public-datasets-ea-gw-logger/1.0"
PAUSE_S="${PAUSE_S:-5}"
STOP_FLAG="${STOP_FLAG:-}"
DEADLINE_EPOCH="${DEADLINE_EPOCH:-0}"
short="${N:0:36}"
FINAL="$RDIR/$N"
WORK="$RDIR/$N.tmp"

if [[ -s "$FINAL/DONE.json" ]] && python3 -I "$EA" done-ok "$FINAL"; then
  echo "[$(date -Is)] skip $short (complete)"
  exit 0
fi
if (( DEADLINE_EPOCH > 0 && $(date +%s) >= DEADLINE_EPOCH )); then
  echo "[$(date -Is)] defer $short (run deadline reached; re-run to resume)"
  exit 3
fi
if [[ -n "$STOP_FLAG" && -e "$STOP_FLAG" ]]; then
  echo "[$(date -Is)] defer $short (API throttling seen in this run)"
  exit 3
fi
rm -rf "$WORK"
mkdir -p "$WORK"
: > "$WORK/parts.list"
start=$(date +%s)

fetch_window() {  # fetch_window <lo|-> <hi>
  local lo="$1" hi="$2" name url code attempt mid days out
  if [[ "$lo" == "-" ]]; then name="w_open_${hi}"; else name="w_${lo}_${hi}"; fi
  url="$API/$N/readings.csv?_limit=$LIMIT&max-date=$hi&_projection=$PROJ"
  [[ "$lo" != "-" ]] && url="$url&mineq-date=$lo"
  for attempt in 1 2 3 4; do
    rm -f "$WORK/$name.part"
    sleep "$PAUSE_S"
    code="$(curl --silent --show-error \
        --connect-timeout 60 --speed-limit 64 --speed-time 600 \
        --user-agent "$UA" -H "Accept-Encoding: gzip" \
        --output "$WORK/$name.part" --write-out '%{http_code}' "$url")" || code="xfer"
    if [[ "$code" == "200" ]]; then
      mv "$WORK/$name.part" "$WORK/$name.csv.gz"
      if out="$(python3 -I "$EA" part "$WORK/$name.csv.gz" "$lo" "$hi" "$WORK/$name.csv.gz.json")"; then
        echo "$name.csv.gz" >> "$WORK/parts.list"
        return 0
      fi
      echo "  $short [$lo,$hi) attempt $attempt: ${out:0:300}"
      rm -f "$WORK/$name.csv.gz"
    elif [[ "$code" == "502" || "$code" == "504" ]]; then
      read -r mid days < <(python3 -I "$EA" mid "$lo" "$hi")
      if (( days > 4 )); then
        echo "  $short [$lo,$hi) HTTP $code (gateway timeout); splitting at $mid"
        rm -f "$WORK/$name.part"
        fetch_window "$lo" "$mid" || return $?
        fetch_window "$mid" "$hi" || return $?
        return 0
      fi
      echo "  $short [$lo,$hi) attempt $attempt: HTTP $code on a ${days}-day window"
    elif [[ "$code" == "403" || "$code" == "429" ]]; then
      echo "  $short [$lo,$hi) HTTP $code (throttled/blocked by the publisher): stopping the run"
      rm -f "$WORK/$name.part"
      [[ -n "$STOP_FLAG" ]] && echo "HTTP $code on $short at $(date -Is)" > "$STOP_FLAG"
      return 2
    else
      echo "  $short [$lo,$hi) attempt $attempt: HTTP/transport $code"
    fi
    sleep $((30 * attempt))
  done
  return 1
}

if fetch_window - "$CUTOFF" \
   && out="$(python3 -I "$EA" finish "$N" "$WORK" "$WORK/parts.list")"; then
  rm -f "$WORK/parts.list"
  rm -rf "$FINAL"
  mv "$WORK" "$FINAL"
  echo "[$(date -Is)] $out secs=$(( $(date +%s) - start ))"
  exit 0
fi
echo "[$(date -Is)] FAILED $short ${out:-}"
exit 1
