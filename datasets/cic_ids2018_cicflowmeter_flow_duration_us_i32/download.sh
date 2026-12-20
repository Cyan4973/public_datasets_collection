#!/usr/bin/env bash
# Fetch the nine pinned CSE-CIC-IDS2018 "Processed Traffic Data for ML
# Algorithms" CICFlowMeter-V3 CSVs (all capture days except the 4.05 GB
# Thuesday-20-02-2018 file) from the public AWS Open Data bucket, one at a time,
# resumably, then validate size, S3 multipart ETag and header.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="cic_ids2018_cicflowmeter_flow_duration_us_i32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# Spaces in the S3 prefix are URL-encoded; 'Thuesday' (not used) is upstream's spelling.
BASE_URL="https://cse-cic-ids2018.s3.amazonaws.com/Processed%20Traffic%20Data%20for%20ML%20Algorithms"
UA="openzl-public-datasets-cic-ids2018-download/1.0"
OUTER_ATTEMPTS=6

INVENTORY="$DOWNLOAD_DIR/download_inventory.jsonl"
: > "$INVENTORY.tmp"

head_check() {
  local url="$1" size="$2" etag="$3" headers got_len got_etag
  headers="$(curl -fsSIL --max-time 60 --retry 5 --retry-delay 10 --retry-all-errors -A "$UA" "$url" | tr -d '\r')"
  got_len="$(printf '%s\n' "$headers" | awk 'tolower($1)=="content-length:"{v=$2} END{print v}')"
  got_etag="$(printf '%s\n' "$headers" | awk 'tolower($1)=="etag:"{v=$2} END{print v}' | tr -d '"')"
  if [[ "$got_len" != "$size" || "$got_etag" != "$etag" ]]; then
    echo "upstream changed for $url: content-length=$got_len (pinned $size) etag=$got_etag (pinned $etag)" >&2
    return 1
  fi
  echo "head ok $url content-length=$got_len etag=$got_etag"
}

fetch() {
  local url="$1" part="$2" size="$3" attempt
  for attempt in $(seq 1 "$OUTER_ATTEMPTS"); do
    if [[ -f "$part" ]] && (( $(stat -c %s "$part") > size )); then
      echo "discarding oversized partial $part"
      rm -f "$part"
    fi
    if [[ -f "$part" ]] && head -c 1 "$part" | grep -q '<'; then
      echo "discarding error-page partial $part"
      rm -f "$part"
    fi
    if [[ -f "$part" ]] && (( $(stat -c %s "$part") == size )); then
      return 0
    fi
    if curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 -A "$UA" -o "$part" "$url"; then
      if (( $(stat -c %s "$part") == size )); then
        return 0
      fi
      echo "short transfer for $url: $(stat -c %s "$part") of $size bytes"
    fi
    echo "fetch attempt $attempt incomplete for $url; sleeping 30 s before resuming"
    sleep 30
  done
  echo "fetch failed repeatedly for $url" >&2
  return 1
}

while IFS=$'\t' read -r day name size etag; do
  [[ -z "$day" || "$day" == \#* ]] && continue
  url="$BASE_URL/$name"
  target="$DOWNLOAD_DIR/$name"
  part="$target.part"
  if [[ -f "$target" ]] && (( $(stat -c %s "$target") == size )); then
    echo "cache_hit $target bytes=$size"
    summary="$(python3 -I "$RECIPE_DIR/scripts/validate_csv.py" "$target" "$size" "$etag" "$day" "$name")"
  else
    rm -f "$target"
    head_check "$url" "$size" "$etag"
    echo "[$(date -Is)] fetch $url expected_bytes=$size"
    fetch "$url" "$part" "$size"
    summary="$(python3 -I "$RECIPE_DIR/scripts/validate_csv.py" "$part" "$size" "$etag" "$day" "$name")"
    mv "$part" "$target"
  fi
  echo "validated $summary"
  printf '%s\n' "$summary" >> "$INVENTORY.tmp"
done < "$RECIPE_DIR/scripts/days.tsv"

mv "$INVENTORY.tmp" "$INVENTORY"
n="$(wc -l < "$INVENTORY")"
if [[ "$n" != 9 ]]; then
  echo "expected 9 validated files, got $n" >&2
  exit 1
fi
echo "files=$n bytes=$(du -cb "$DOWNLOAD_DIR"/*_TrafficForML_CICFlowMeter.csv | tail -1 | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
