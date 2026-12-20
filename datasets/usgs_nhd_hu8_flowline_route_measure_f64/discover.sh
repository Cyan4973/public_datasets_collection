#!/usr/bin/env bash
# Discovery (run once by the recipe author; download.sh does NOT call it).
# Pins sources.tsv: ~5 HU8 units per HU2 region, the byte range of the
# Shape/NHDFlowline.shp local ZIP member inside each HU8 shapefile zip,
# its CRC32 and sizes, plus the zip size / ETag / LastModified.
#   1. anonymous S3 ListObjectsV2 of the HU8/Shape prefix (continuation tokens)
#   2. select evenly spaced keys per HU2 (+1 alternate per slot)
#   3. 8 KiB tail range of each candidate zip -> central directory
#   4. 512-byte range at each chosen member's local header -> data offset
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="usgs_nhd_hu8_flowline_route_measure_f64"
WORK="$REPO_ROOT/$DATA_DIR/discovery/$DATASET_ID"
LOG_DIR="$REPO_ROOT/$DATA_DIR/logs/$DATASET_ID"
PY="python3 -I $RECIPE_DIR/scripts/nhd_flowline_m.py"
BASE="https://prd-tnm.s3.amazonaws.com"
PREFIX="StagedProducts/Hydrography/NHD/HU8/Shape/"
UA="openzl-public-datasets-usgs-nhd-discover/1.0"

mkdir -p "$WORK/list" "$WORK/tails" "$LOG_DIR"
exec > >(tee "$LOG_DIR/discover.latest.log") 2>&1
echo "[$(date -Is)] discover start"

rm -f "$WORK"/list/page_*.xml
page=0
next_ct=""
while :; do
  page=$((page + 1))
  out="$WORK/list/page_$(printf %03d "$page").xml"
  args=(--data-urlencode "list-type=2" --data-urlencode "prefix=$PREFIX")
  [[ -n "$next_ct" ]] && args+=(--data-urlencode "continuation-token=$next_ct")
  curl -fsSG --retry 5 --retry-delay 3 --max-time 120 -A "$UA" "${args[@]}" "$BASE/" -o "$out"
  next_ct="$(grep -o '<NextContinuationToken>[^<]*' "$out" | sed 's/<NextContinuationToken>//' || true)"
  [[ -z "$next_ct" ]] && break
done
echo "listing_pages=$page"

$PY select --list-dir "$WORK/list" --out "$WORK/candidates.tsv"

tail -n +2 "$WORK/candidates.tsv" | while IFS=$'\t' read -r hu2 slot rank hu8 key size etag lm; do
  t="$WORK/tails/$hu8.tail"
  [[ -s "$t" ]] && continue
  curl -fsS --retry 5 --retry-delay 3 --max-time 60 -A "$UA" \
    -H "If-Match: \"$etag\"" -r "-8192" "$BASE/$key" -o "$t"
done

$PY finalize --candidates "$WORK/candidates.tsv" --tail-dir "$WORK/tails" \
  --need-local-headers "$WORK/local_headers.tsv"

while IFS=$'\t' read -r hu8 key lho etag; do
  curl -fsS --retry 5 --retry-delay 3 --max-time 60 -A "$UA" \
    -H "If-Match: \"$etag\"" -r "$lho-$((lho + 511))" "$BASE/$key" -o "$WORK/tails/$hu8.lh"
done < "$WORK/local_headers.tsv"

$PY finalize --candidates "$WORK/candidates.tsv" --tail-dir "$WORK/tails" \
  --out "$RECIPE_DIR/sources.tsv"
echo "[$(date -Is)] discover done"
