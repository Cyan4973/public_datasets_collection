#!/usr/bin/env bash
# Provenance only (download.sh/build.sh never call it): re-derive sources.tsv.
#  1. list s3://virtual-shizuoka/2019/MMS/ anonymously (ListObjectsV2, paged)
#  2. keep 2019/MMS/Ground zips of 40..110 MB, select 30 evenly spaced by key
#  3. range-GET the first 1 MiB and last 64 KiB of each selected zip to read the
#     zip central directory and the deflated LAS header
#  4. write sources.tsv.new (compare with the committed sources.tsv)
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ROOT="$DATA_DIR" ;; *) ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="virtual_shizuoka_fy2019_mms_las_intensity_u16"
WORK="$ROOT/downloads/$DATASET_ID/discover"
LOG_DIR="$ROOT/logs/$DATASET_ID"
BUCKET="https://virtual-shizuoka.s3.ap-northeast-1.amazonaws.com/"
mkdir -p "$WORK/pages" "$WORK/probe" "$LOG_DIR"
exec > >(tee "$LOG_DIR/discover.latest.log") 2>&1
echo "[$(date -Is)] discover start"

rm -f "$WORK"/pages/*.xml
next_marker=""; page=0
while :; do
  page=$((page + 1))
  args=(-G "$BUCKET" --data-urlencode "list-type=2" --data-urlencode "prefix=2019/MMS/")
  [[ -z "$next_marker" ]] || args+=(--data-urlencode "continuation-""token=$next_marker")
  curl -sS --fail --retry 5 --max-time 120 "${args[@]}" -o "$WORK/pages/$page.xml"
  next_marker="$(sed -n 's:.*<NextContinuationToken>\([^<]*\)</NextContinuationToken>.*:\1:p' "$WORK/pages/$page.xml")"
  [[ -n "$next_marker" ]] || break
done
python3 -I "$RECIPE_DIR/scripts/select_tiles.py" listing "$WORK/listing_2019_mms.tsv" "$WORK"/pages/*.xml

python3 -I "$RECIPE_DIR/scripts/select_tiles.py" band "$WORK/listing_2019_mms.tsv" > "$WORK/band.tsv"
while IFS=$'\t' read -r key size; do
  tile="$(basename "$key" .zip)"
  [[ -s "$WORK/probe/$tile.head" ]] || curl -sS --fail --retry 5 --max-time 120 -r 0-1048575 -o "$WORK/probe/$tile.head" "$BUCKET$key"
  [[ -s "$WORK/probe/$tile.tail" ]] || curl -sS --fail --retry 5 --max-time 120 -r $((size - 65536))-$((size - 1)) -o "$WORK/probe/$tile.tail" "$BUCKET$key"
done < "$WORK/band.tsv"

python3 -I "$RECIPE_DIR/scripts/select_tiles.py" select "$WORK/listing_2019_mms.tsv" "$WORK/probe" "$RECIPE_DIR/sources.tsv.new"
echo "[$(date -Is)] discover done; diff against sources.tsv (sha256 column is "-" until pinned after the first download)"
