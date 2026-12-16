#!/usr/bin/env bash
# Re-derive sources.tsv (documentation / audit only; download.sh never calls it).
#
# 1. Anonymous S3 ListObjectsV2 of s3://noaa-ocs-nationalbathymetry-pds/BlueTopo/
#    with continuation tokens (23,358 keys in 24 pages on 2026-12-16: 11,679
#    tile .tiff + 11,678 .aux.xml + the tile-scheme GeoPackage).
# 2. Keep keys BlueTopo/BH??????/BlueTopo_BH??????_YYYYMMDD.tiff (10,858 tiles of
#    the 4 m BH tile class; BC2 16 m, BF2 8 m and BJ5 tiles are not considered),
#    sort them bytewise and take every STRIDE-th key (scripts/bluetopo.py
#    candidates).
# 3. For every candidate, range-GET the first 32 KB of the GeoTIFF (IFD 0 with
#    all its tag values, incl. the GDAL_METADATA band statistics) and GET the
#    ~10 KB .tiff.aux.xml (raster attribute table of the Contributor band,
#    with per-contributor license_name).
# 4. scripts/bluetopo.py select keeps candidates whose IFD 0 has the pinned
#    layout (4.0 m pixels, 3 x float32 interleaved, Deflate, predictor 1,
#    512 x 512 tiles, no sparse tile, nodata nan), whose band-1 GDAL
#    STATISTICS_VALID_PERCENT is >= 90 and whose contributors are all
#    license_name cc0-1.0.
#
# Usage: bash discover.sh [SCRATCH_DIR]   (prints sources.tsv on stdout)
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRATCH="${1:-$(mktemp -d /tmp/bluetopo_discover.XXXXXX)}"
BASE="https://noaa-ocs-nationalbathymetry-pds.s3.amazonaws.com"
PY="$RECIPE_DIR/scripts/bluetopo.py"
mkdir -p "$SCRATCH/pages" "$SCRATCH/probe"

if [[ ! -s "$SCRATCH/keys.tsv" ]]; then
  rm -f "$SCRATCH"/pages/*.xml
  tok=""
  page=0
  while :; do
    page=$((page + 1))
    f="$SCRATCH/pages/p$(printf %04d "$page").xml"
    args=(--data-urlencode "list-type=2" --data-urlencode "prefix=BlueTopo/")
    [[ -n "$tok" ]] && args+=(--data-urlencode "continuation-token=$tok")
    curl --fail --silent --show-error --max-time 120 --retry 5 --retry-delay 5 -G "$BASE/" "${args[@]}" -o "$f"
    tok="$(grep -o '<NextContinuationToken>[^<]*' "$f" | sed 's/<NextContinuationToken>//' || true)"
    [[ -n "$tok" ]] || break
  done
  echo "listed $page pages" >&2
  # <Contents> -> key, size, etag (quotes stripped), last_modified
  cat "$SCRATCH"/pages/p*.xml | tr -d '\n' | sed 's#<Contents>#\n<Contents>#g' \
    | sed -n 's#.*<Key>\([^<]*\)</Key><LastModified>\([^<]*\)</LastModified><ETag>&quot;\([^&]*\)&quot;</ETag>.*<Size>\([0-9]*\)</Size>.*#\1\t\4\t\3\t\2#p' \
    | LC_ALL=C sort > "$SCRATCH/keys.tsv"
fi
echo "keys: $(wc -l < "$SCRATCH/keys.tsv")" >&2

python3 -I "$PY" candidates "$SCRATCH/keys.tsv" > "$SCRATCH/candidates.tsv"
while IFS=$'\t' read -r idx key; do
  tile="$(basename "$(dirname "$key")")"
  [[ -s "$SCRATCH/probe/$tile.hdr" ]] || curl --fail --silent --show-error --max-time 60 --retry 3 \
    --range 0-32767 -o "$SCRATCH/probe/$tile.hdr" "$BASE/$key" || rm -f "$SCRATCH/probe/$tile.hdr"
  [[ -s "$SCRATCH/probe/$tile.aux.xml" ]] || curl --fail --silent --show-error --max-time 60 --retry 3 \
    -o "$SCRATCH/probe/$tile.aux.xml" "$BASE/$key.aux.xml" || rm -f "$SCRATCH/probe/$tile.aux.xml"
done < "$SCRATCH/candidates.tsv"

python3 -I "$PY" select "$SCRATCH/keys.tsv" "$SCRATCH/probe"
