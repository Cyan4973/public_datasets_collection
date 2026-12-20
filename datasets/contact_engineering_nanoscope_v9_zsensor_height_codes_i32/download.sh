#!/usr/bin/env bash
# Fetch header + first image (the ZSensor "Height Sensor" int32 raster) of the
# 121 pinned Bruker Nanoscope v9/v10 AFM files on 21 contact.engineering
# publications (CC BY 4.0 / CC0 1.0).
#
# The datafile URLs are signed S3 links that expire (about 1 h), so the
# surface record is re-queried immediately before every ranged GET.
# sources.tsv pins topography id, datafile id, filename, full object size,
# S3 ETag, the prefix length (= File list Data length + first image Data
# length, read from each header during selection) and the SHA-256 of the
# first 96 KiB.  Each response must be 206 with Content-Range
# "bytes 0-<prefix-1>/<pinned size>" and the pinned ETag, and the payload
# must parse as a v9/v10 Nanoscope file whose first image is the pinned
# 4-byte ZSensor channel in the pinned regime.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="contact_engineering_nanoscope_v9_zsensor_height_codes_i32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
API_DIR="$DOWNLOAD_DIR/api"
RAW_DIR="$DOWNLOAD_DIR/nanoscope"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-contact-engineering-download/1.0"
API="https://contact.engineering"
SOURCES="$RECIPE_DIR/sources.tsv"
TOOL="$RECIPE_DIR/scripts/nanoscope_zsensor.py"
EXPECTED_FILES=121
EXPECTED_BYTES=238395968

mkdir -p "$API_DIR" "$RAW_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$TOOL" selftest

fetch_json() {
  local url="$1" out="$2"
  curl --globoff --fail --silent --show-error --location \
    --retry 5 --retry-delay 5 --retry-all-errors --max-time 300 \
    --user-agent "$UA" -H 'Accept: application/json' \
    --output "$out.part" "$url" || return 1
  python3 -I -c 'import json,sys; json.load(open(sys.argv[1], encoding="utf-8"))' "$out.part" || return 1
  mv "$out.part" "$out"
}

# Publication records: license, DOI and surface link (always re-fetched).
while read -r pub; do
  fetch_json "$API/go/publication/$pub/" "$API_DIR/publication_$pub.json"
done < <(awk -F'\t' 'NR > 1 { print $2 }' "$SOURCES" | sort -u -n)
python3 -I "$TOOL" licenses --sources "$SOURCES" --api-dir "$API_DIR"

fetch_prefix() {
  # $1 topography, $2 surface, $3 prefix bytes, $4 target
  local topo="$1" surface="$2" prefix="$3" target="$4" url
  # Called inside an if-condition, where errexit is off: check every step.
  rm -f "$API_DIR/surface_$surface.json"
  fetch_json "$API/manager/api/surface/$surface/" "$API_DIR/surface_$surface.json" || return 1
  url="$(python3 -I "$TOOL" resolve-one --sources "$SOURCES" \
    --surface-json "$API_DIR/surface_$surface.json" --topography-id "$topo")" || return 1
  [[ -n "$url" ]] || return 1
  rm -f "$target.part" "$target.http.part"
  curl --globoff --fail --silent --show-error --location \
    --retry 5 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 \
    --range "0-$((prefix - 1))" --dump-header "$target.http.part" \
    --user-agent "$UA" --output "$target.part" "$url"
}

count=0
total=0
while IFS=$'\t' read -r series pub surface topo datafile filename fsize etag prefix rest; do
  [[ "$series" != "series" ]] || continue
  safe="$(printf '%s' "$filename" | sed 's/[^A-Za-z0-9._-]/_/g')"
  target="$RAW_DIR/${topo}_${safe}.prefix"
  http="$RAW_DIR/${topo}_${safe}.http"
  if [[ -s "$target" && -s "$http" ]] && python3 -I "$TOOL" check-fetch "$target" \
      --sources "$SOURCES" --topography-id "$topo" --headers "$http" >/dev/null 2>&1; then
    echo "cache_hit topography=$topo file=$filename"
  else
    rm -f "$target" "$http"
    ok=0
    for attempt in 1 2 3; do
      echo "fetch topography=$topo surface=$surface bytes=$prefix of $fsize attempt=$attempt"
      if fetch_prefix "$topo" "$surface" "$prefix" "$target" \
          && python3 -I "$TOOL" check-fetch "$target.part" --sources "$SOURCES" \
               --topography-id "$topo" --headers "$target.http.part"; then
        ok=1
        break
      fi
      echo "retry topography=$topo after failed attempt $attempt" >&2
      sleep 10
    done
    if [[ "$ok" != 1 ]]; then
      echo "giving up on topography=$topo" >&2
      exit 1
    fi
    mv "$target.http.part" "$http"
    mv "$target.part" "$target"
  fi
  actual="$(stat -c %s "$target")"
  [[ "$actual" = "$prefix" ]] || { echo "size mismatch topography=$topo $actual != $prefix" >&2; exit 1; }
  count=$((count + 1))
  total=$((total + actual))
done < "$SOURCES"

[[ "$count" = "$EXPECTED_FILES" ]] || { echo "unexpected file count $count" >&2; exit 1; }
[[ "$total" = "$EXPECTED_BYTES" ]] || { echo "unexpected total bytes $total" >&2; exit 1; }
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$total"
