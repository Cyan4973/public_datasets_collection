#!/usr/bin/env bash
# Download the 29 pinned EPA CAMPD 2023 state hourly-emissions bulk CSVs
# (about 2.26 GB) listed in sources.tsv.
#
# Each file is fetched resumably with curl -C - into <name>.part, then
# validated (scripts/validate_download.py): pinned size, the S3 multipart ETag
# recomputed locally (5 MiB parts, a real content checksum), the pinned
# 32-column header, and every row's State/Date/Hour. Only then is it renamed.
# Observed bytes, ETag, sha256, row and unit counts are written to
# $DATA_DIR/logs/<id>/observed_sources.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="epa_campd_hourly_unit_gross_load_mw_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
VALIDATOR="$RECIPE_DIR/scripts/validate_download.py"
UA="openzl-public-datasets-campd/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

OBSERVED="$LOG_DIR/observed_sources.tsv"
printf 'state\tfile\tvalidation\n' > "$OBSERVED.tmp"

while IFS=$'\t' read -r -u 3 state size etag lastmod url; do
  [ "$state" = "state" ] && continue
  [ -n "$state" ] || continue
  name="$(basename "$url")"
  out="$DOWNLOAD_DIR/$name"

  if [ -s "$out" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    if line="$(python3 -I "$VALIDATOR" "$out" "$state" "$size" "$etag")"; then
      echo "cache_hit $line"
      printf '%s\t%s\t%s\n' "$state" "$name" "$line" >> "$OBSERVED.tmp"
      continue
    fi
    echo "cached $name failed validation; re-downloading"
    rm -f "$out"
  fi

  # Liveness: one-byte range GET (follows redirects); must be 206/200.
  code="$(curl -sS -L -o /dev/null -w '%{http_code}' -r 0-0 --max-time 60 \
    --retry 5 --retry-delay 5 --retry-all-errors --user-agent "$UA" "$url")"
  if [ "$code" != "206" ] && [ "$code" != "200" ]; then
    echo "FATAL: $name not live (HTTP $code)" >&2
    exit 1
  fi

  # A stale .part larger than the pinned size cannot be resumed.
  if [ -f "$out.part" ] && [ "$(stat -c %s "$out.part")" -gt "$size" ]; then
    rm -f "$out.part"
  fi
  if [ -f "$out.part" ] && [ "$(stat -c %s "$out.part")" -eq "$size" ]; then
    echo "[$(date -Is)] $state .part already complete ($size bytes)"
  else
    echo "[$(date -Is)] fetching $state ($size bytes, Last-Modified $lastmod) $url"
    curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --max-filesize 1000000000 --user-agent "$UA" \
      --output "$out.part" "$url"
  fi
  if ! line="$(python3 -I "$VALIDATOR" "$out.part" "$state" "$size" "$etag")"; then
    echo "FATAL: $name failed validation (upstream reissued? see sources.tsv); removing .part" >&2
    rm -f "$out.part"
    exit 1
  fi
  mv "$out.part" "$out"
  echo "downloaded $line"
  printf '%s\t%s\t%s\n' "$state" "$name" "$line" >> "$OBSERVED.tmp"
done 3< "$SOURCES"

mv "$OBSERVED.tmp" "$OBSERVED"
count="$(tail -n +2 "$OBSERVED" | wc -l | tr -d ' ')"
expected="$(tail -n +2 "$SOURCES" | grep -c .)"
if [ "$count" != "$expected" ]; then
  echo "FATAL: validated $count of $expected files" >&2
  exit 1
fi
total="$(tail -n +2 "$OBSERVED" | sed -n 's/.* bytes=\([0-9]*\).*/\1/p' | awk '{s+=$1} END {print s}')"
echo "files=$count total_bytes=$total observed=$OBSERVED"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
