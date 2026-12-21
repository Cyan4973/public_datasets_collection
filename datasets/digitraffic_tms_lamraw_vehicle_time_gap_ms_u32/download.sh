#!/usr/bin/env bash
# Fetch the 240 pinned Digitraffic TMS (LAM) raw station-day files listed in
# sources.tsv (60 stations x 4 Wednesdays of 2024), resumably, then validate
# size, MD5 against the pinned single-part S3 ETag, and first-row schema.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="digitraffic_tms_lamraw_vehicle_time_gap_ms_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-collection/1.0"
EXPECTED_FILES=240
EXPECTED_BYTES=463923565

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

count=0
bytes=0
while IFS=$'\t' read -r tms name rank date doy filename size_bytes etag last_modified url; do
  [[ "$tms" != "tms_number" ]] || continue
  [[ "$url" == "https://tie.digitraffic.fi/api/tms/v1/history/raw/$filename" ]] || { echo "bad url row: $url" >&2; exit 1; }
  target="$DOWNLOAD_DIR/$filename"
  if [[ -f "$target" && "$(stat -c %s "$target")" = "$size_bytes" ]]; then
    echo "cache_hit $filename bytes=$size_bytes"
  else
    rm -f "$target"
    part="$target.part"
    if [[ -f "$part" && "$(stat -c %s "$part")" -gt "$size_bytes" ]]; then
      echo "discarding oversized partial $part"
      rm -f "$part"
    fi
    if [[ ! -f "$part" || "$(stat -c %s "$part")" != "$size_bytes" ]]; then
      echo "fetch rank=$rank tms=$tms date=$date bytes=$size_bytes url=$url"
      curl --globoff --fail --location --silent --show-error \
        --continue-at - --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 --max-filesize 20000000 \
        --user-agent "$UA" --header "Digitraffic-User: $UA" \
        --output "$part" "$url"
    fi
    actual="$(stat -c %s "$part")"
    if [[ "$actual" != "$size_bytes" ]]; then
      echo "size mismatch $filename expected=$size_bytes actual=$actual (file regenerated upstream?); removing partial" >&2
      rm -f "$part"
      exit 1
    fi
    mv "$part" "$target"
  fi
  count=$((count + 1))
  bytes=$((bytes + size_bytes))
done < "$RECIPE_DIR/sources.tsv"

[[ "$count" = "$EXPECTED_FILES" ]] || { echo "unexpected file count $count" >&2; exit 1; }
[[ "$bytes" = "$EXPECTED_BYTES" ]] || { echo "unexpected byte total $bytes" >&2; exit 1; }

echo "[$(date -Is)] validating size, MD5/ETag and first-row schema"
python3 -I "$RECIPE_DIR/scripts/lamraw_gap.py" check-download \
  --data-root "$DATA_ROOT" --sources "$RECIPE_DIR/sources.tsv" --delete-bad

echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$bytes"
