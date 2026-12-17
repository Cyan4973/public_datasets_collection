#!/usr/bin/env bash
# Fetch day files cache-t-00 .. cache-t-13 (text cluster, two consecutive
# weeks) of the Wikimedia Caching Dataset 2019, one at a time, resumably,
# with pinned content-length and etag, then validate each one semantically.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="wikimedia_caching2019_text_cdn_ttfb_us_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

BASE_URL="https://analytics.wikimedia.org/published/datasets/caching/2019/text"
UA="openzl-public-datasets-wikimedia-caching2019-download/1.0"
# analytics.wikimedia.org answers HTTP 429 to bursts: pause between requests.
PAUSE_SECONDS="${PAUSE_SECONDS:-20}"
OUTER_ATTEMPTS=6

INVENTORY="$DOWNLOAD_DIR/download_inventory.jsonl"
: > "$INVENTORY.tmp"

head_check() {
  # Pin content-length and etag with a HEAD request (retried on 429).
  local url="$1" size="$2" etag="$3" headers attempt
  for attempt in $(seq 1 "$OUTER_ATTEMPTS"); do
    if headers="$(curl -fsSIL --max-time 60 --retry 5 --retry-delay 30 --retry-all-errors -A "$UA" "$url" | tr -d '\r')"; then
      local got_len got_etag
      got_len="$(printf '%s\n' "$headers" | awk 'tolower($1)=="content-length:"{v=$2} END{print v}')"
      got_etag="$(printf '%s\n' "$headers" | awk 'tolower($1)=="etag:"{v=$2} END{print v}')"
      if [[ "$got_len" != "$size" || "$got_etag" != "$etag" ]]; then
        echo "upstream changed for $url: content-length=$got_len (pinned $size) etag=$got_etag (pinned $etag)" >&2
        return 1
      fi
      echo "head ok $url content-length=$got_len etag=$got_etag"
      return 0
    fi
    echo "HEAD attempt $attempt failed for $url; sleeping 120 s"
    sleep 120
  done
  echo "HEAD failed repeatedly for $url" >&2
  return 1
}

fetch() {
  local url="$1" part="$2" size="$3" attempt
  for attempt in $(seq 1 "$OUTER_ATTEMPTS"); do
    if [[ -f "$part" ]] && (( $(stat -c %s "$part") > size )); then
      echo "discarding oversized partial $part"
      rm -f "$part"
    fi
    if [[ -f "$part" ]] && [[ "$(head -c 2 "$part" | od -An -tx1 | tr -d ' \n')" != "1f8b" ]]; then
      echo "discarding non-gzip partial $part"
      rm -f "$part"
    fi
    if [[ -f "$part" ]] && (( $(stat -c %s "$part") == size )); then
      return 0
    fi
    if curl -fL -C - --retry 10 --retry-delay 30 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 -A "$UA" -o "$part" "$url"; then
      if (( $(stat -c %s "$part") == size )); then
        return 0
      fi
      echo "short transfer for $url: $(stat -c %s "$part") of $size bytes"
    fi
    echo "fetch attempt $attempt incomplete for $url; sleeping 120 s before resuming"
    sleep 120
  done
  echo "fetch failed repeatedly for $url" >&2
  return 1
}

first=1
while read -r day size etag; do
  name="cache-t-$day.gz"
  url="$BASE_URL/$name"
  target="$DOWNLOAD_DIR/$name"
  part="$target.part"
  if [[ -f "$target" ]] && (( $(stat -c %s "$target") == size )); then
    echo "cache_hit $target bytes=$size"
    summary="$(python3 -I "$RECIPE_DIR/scripts/validate_day.py" "$target" "$day" "$size")"
  else
    rm -f "$target"
    (( first )) || sleep "$PAUSE_SECONDS"
    head_check "$url" "$size" "$etag"
    sleep 3
    echo "[$(date -Is)] fetch $url expected_bytes=$size"
    fetch "$url" "$part" "$size"
    summary="$(python3 -I "$RECIPE_DIR/scripts/validate_day.py" "$part" "$day" "$size")"
    summary="${summary//\"$name.part\"/\"$name\"}"
    mv "$part" "$target"
    first=0
  fi
  echo "validated $summary"
  printf '%s\n' "$summary" >> "$INVENTORY.tmp"
done < <(python3 -I "$RECIPE_DIR/scripts/days.py")

mv "$INVENTORY.tmp" "$INVENTORY"
echo "files=$(wc -l < "$INVENTORY") bytes=$(du -cb "$DOWNLOAD_DIR"/cache-t-*.gz | tail -1 | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
