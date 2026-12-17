#!/usr/bin/env bash
# Range-fetch, for each of the 72 pinned ISCCP H-series HXG v01r00 files in
# sources.tsv (00:00 UTC, 1st day of every odd month, 2005..2016), only the
# bytes needed to decode the 'iprs' variable:
#
#   1. head range [0, 256 KiB)  : superblock, root group, link heap, all
#      variable object headers, chunk B-trees and the pretab table chunk
#   2. tail range (last 64 KiB) : root-group global attributes (id,
#      product_version, isccp_year/month/day/gmt, license)
#   3. the 4 deflate chunks of iprs (900 x 1800 each, ~0.6-0.7 MB compressed),
#      at the addresses read from the head's chunk B-tree
#
# Every range response must be HTTP 206 with Content-Range total equal to the
# pinned file size and Last-Modified equal to the pinned listing time
# (scripts/isccp.py check-headers).  If the metadata cannot be resolved from
# the head/tail (plan exit code 3), the head/tail are widened to 1 MiB and
# then 4 MiB.  After all ranges are present, the file is fully validated
# (HDF5 metadata checksums, global and iprs attributes, pinned pretab sha256,
# every chunk inflating to exactly 1,620,000 bytes with a valid zlib adler32,
# fill fraction and degeneracy policy) and the sha256 of every piece is
# recorded in pieces.sha256, then COMPLETE is written.  Completed files are
# re-checked and skipped on re-runs; pieces are small (<= 4 MiB), so an
# invalid or partial piece is discarded and fetched again.
# NCEI publishes no per-file checksums for this product.
# Anonymous HTTPS only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="ncei_isccp_h_hxg_ir_cloud_top_pressure_codes_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
PY="$RECIPE_DIR/scripts/isccp.py"
EXPECTED=72
MAX_TRIES=4
UA="openzl-public-datasets-isccp/1.0"
LEVELS=("262144 65536" "1048576 1048576" "4194304 4194304")

mkdir -p "$DOWNLOAD_DIR/files" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

export PYTHONDONTWRITEBYTECODE=1
python3 -I "$PY" selftest

# fetch_range URL START LENGTH DIR SIZE MTIME -> DIR/r_<START:011d>_<LENGTH>.bin
fetch_range() {
  local url="$1" start="$2" length="$3" dir="$4" size="$5" mtime="$6"
  local end=$((start + length - 1))
  local out
  out="$dir/$(printf 'r_%011d_%d.bin' "$start" "$length")"
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$length" ]; then
    return 0
  fi
  local try
  for try in $(seq 1 "$MAX_TRIES"); do
    rm -f "$out.part" "$out.hdr"
    if curl --fail --silent --show-error --location \
        --retry 5 --retry-delay 5 --retry-all-errors \
        --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" --range "$start-$end" \
        --dump-header "$out.hdr" --output "$out.part" "$url"; then
      if [ "$(stat -c %s "$out.part")" = "$length" ] && \
         python3 -I "$PY" check-headers --headers "$out.hdr" --size "$size" \
           --start "$start" --end "$end" --mtime "$mtime"; then
        mv "$out.part" "$out"
        rm -f "$out.hdr"
        return 0
      fi
    fi
    echo "range $start+$length of $url failed (attempt $try); retrying"
    sleep 10
  done
  rm -f "$out.part" "$out.hdr"
  echo "FATAL: could not fetch range $start+$length of $url" >&2
  exit 1
}

tail -n +2 "$SOURCES" | while IFS=$'\t' read -r day filename size mtime; do
  ymd="${day//-/}"
  url="https://www.ncei.noaa.gov/data/international-satellite-cloud-climate-project-isccp-h-series-data/access/isccp/hxg/${ymd:0:6}/$filename"
  dir="$DOWNLOAD_DIR/files/$ymd"
  if [ -f "$dir/COMPLETE" ]; then
    if python3 -I "$PY" check --sources "$SOURCES" --date "$day" --dir "$dir" >/dev/null; then
      continue
    fi
    echo "discarding invalid local pieces of $day"
    rm -rf "$dir"
  fi
  mkdir -p "$dir"
  rm -f "$dir"/*.part "$dir"/*.hdr "$dir/COMPLETE" "$dir/pieces.sha256"
  resolved=0
  for level in "${LEVELS[@]}"; do
    read -r head_len tail_len <<<"$level"
    fetch_range "$url" 0 "$head_len" "$dir" "$size" "$mtime"
    fetch_range "$url" $((size - tail_len)) "$tail_len" "$dir" "$size" "$mtime"
    set +e
    python3 -I "$PY" plan --sources "$SOURCES" --date "$day" --dir "$dir" >"$dir/plan.txt"
    rc=$?
    set -e
    if [ "$rc" = "0" ]; then resolved=1; break; fi
    if [ "$rc" != "3" ]; then echo "FATAL: plan failed for $day (rc=$rc)" >&2; exit 1; fi
    echo "$day: widening head/tail beyond $head_len/$tail_len bytes"
  done
  if [ "$resolved" != "1" ]; then
    echo "FATAL: metadata of $day not resolvable with a 4 MiB head/tail" >&2
    exit 1
  fi
  while read -r addr length; do
    [ -n "$addr" ] || continue
    fetch_range "$url" "$addr" "$length" "$dir" "$size" "$mtime"
  done <"$dir/plan.txt"
  rm -f "$dir/plan.txt"
  python3 -I "$PY" check --sources "$SOURCES" --date "$day" --dir "$dir" --record
done

count="$(find "$DOWNLOAD_DIR/files" -mindepth 2 -maxdepth 2 -name COMPLETE | wc -l)"
if [ "$count" != "$EXPECTED" ]; then
  echo "FATAL: expected $EXPECTED complete files, found $count" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
