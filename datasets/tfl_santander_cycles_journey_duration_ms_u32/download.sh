#!/usr/bin/env bash
# Fetch the 85 pinned TfL Santander Cycles JourneyDataExtract CSVs (2023-2025)
# listed in sources.tsv. Each file is checked for exact size, the S3 ETag
# (MD5 or multipart MD5 with the publisher's 17,179,870-byte part size) and the
# exact 11-column 'Total duration (ms)' header before it is accepted.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="tfl_santander_cycles_journey_duration_ms_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
CSV_DIR="$DOWNLOAD_DIR/csv"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-tfl-cycles-download/1.0"
CHECK="python3 -I $RECIPE_DIR/scripts/tfl_journeys.py check-file"

mkdir -p "$CSV_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

PLAN="$DOWNLOAD_DIR/download_plan.tsv"
printf 'number\tfilename\tsize_bytes\tetag\tsha256\turl\n' > "$PLAN.tmp"

count=0
total=0
while IFS=$'\t' read -r number key filename size_bytes etag part_size last_modified period_start period_end url; do
  [[ "$number" != "number" ]] || continue
  target="$CSV_DIR/$filename"
  verified="$target.verified"
  if [[ -s "$target" && -s "$verified" && "$(stat -c %s "$target")" = "$size_bytes" ]] \
    && grep -q "^$etag " "$verified"; then
    sha="$(awk '{print $2}' "$verified")"
    echo "cache_hit file=$filename bytes=$size_bytes"
  else
    rm -f "$verified"
    part="$target.part"
    if [[ -s "$target" && ! -s "$part" ]]; then mv "$target" "$part"; fi
    if [[ -s "$part" ]] && (( $(stat -c %s "$part") > size_bytes )); then
      echo "oversized partial, restarting file=$filename"
      rm -f "$part"
    fi
    if [[ ! -s "$part" ]] || (( $(stat -c %s "$part") < size_bytes )); then
      echo "fetch file=$filename bytes=$size_bytes"
      curl --globoff --fail --silent --show-error --location \
        -C - --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" --output "$part" "$url"
    fi
    if ! sha="$($CHECK --path "$part" --size "$size_bytes" --etag "$etag" --part-size "$part_size")"; then
      echo "payload validation failed file=$filename; removing partial" >&2
      rm -f "$part"
      exit 1
    fi
    mv "$part" "$target"
    printf '%s %s\n' "$etag" "$sha" > "$verified"
    echo "verified file=$filename etag=$etag sha256=$sha"
  fi
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$number" "$filename" "$size_bytes" "$etag" "$sha" "$url" >> "$PLAN.tmp"
  count=$((count + 1))
  total=$((total + size_bytes))
done < "$RECIPE_DIR/sources.tsv"

[[ "$count" = 85 ]] || { echo "unexpected file count: $count" >&2; exit 1; }
[[ "$total" = 4348435514 ]] || { echo "unexpected total bytes: $total" >&2; exit 1; }
mv "$PLAN.tmp" "$PLAN"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$total"
