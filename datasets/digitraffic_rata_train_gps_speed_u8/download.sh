#!/usr/bin/env bash
# Fetch the 60 pinned Digitraffic daily train-location dumps (2024-01-01 ..
# 2024-02-29) listed in sources.tsv, then validate size, S3 ETag (recomputed
# locally), zip structure, CRC-32 and JSON prefix of every file.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="digitraffic_rata_train_gps_speed_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-collection/1.0"
EXPECTED_FILES=60
EXPECTED_BYTES=1091678599

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

count=0
bytes=0
while IFS=$'\t' read -r date filename size_bytes s3_etag last_modified url; do
  [[ "$date" != "date" ]] || continue
  target="$DOWNLOAD_DIR/$filename"
  if [[ -f "$target" && "$(stat -c %s "$target")" = "$size_bytes" ]]; then
    echo "cache_hit date=$date bytes=$size_bytes"
  else
    rm -f "$target"
    part="$target.part"
    if [[ -f "$part" && "$(stat -c %s "$part")" -gt "$size_bytes" ]]; then
      echo "discarding oversized partial $part"
      rm -f "$part"
    fi
    if [[ ! -f "$part" || "$(stat -c %s "$part")" != "$size_bytes" ]]; then
      echo "fetch date=$date bytes=$size_bytes url=$url"
      curl --globoff --fail --location --silent --show-error \
        --continue-at - --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 --max-filesize 30000000 \
        --user-agent "$UA" --header "Digitraffic-User: $UA" \
        --output "$part" "$url"
    fi
    actual="$(stat -c %s "$part")"
    if [[ "$actual" != "$size_bytes" ]]; then
      echo "size mismatch date=$date expected=$size_bytes actual=$actual; removing partial" >&2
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

echo "[$(date -Is)] validating ETag, zip member, CRC-32 and JSON prefix"
python3 -I "$RECIPE_DIR/scripts/rata_speed.py" check-download \
  --data-root "$DATA_ROOT" --sources "$RECIPE_DIR/sources.tsv" --delete-bad

echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$bytes"
