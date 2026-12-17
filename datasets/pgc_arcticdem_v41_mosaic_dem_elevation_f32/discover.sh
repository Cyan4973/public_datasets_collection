#!/usr/bin/env bash
# Re-derive sources.tsv (documentation / audit only; download.sh never calls it).
#
# 1. Anonymous S3 ListObjectsV2 of s3://pgc-opendata-dems/arcticdem/mosaics/v4.1/32m/
#    with continuation tokens (28 pages on 2026-12-16); keep the 2,485
#    *_32m_v4.1_dem.tif keys with their size, ETag and LastModified. 2,191 of
#    them are multipart uploads (ETag "<md5>-N"); a HEAD with ?partNumber=1
#    on 07_41_32m_v4.1_dem.tif returned Content-Length 8388608 and
#    x-amz-mp-parts-count 2, and every listed part count equals
#    ceil(size / 8 MiB), so the S3 ETag is checkable with 8 MiB parts.
# 2. Take keys at byte-sorted indices 32, 96, 160, ..., 2464 (i % 64 == 32:
#    39 candidates) and fetch the PGC per-tile <tile>_32m_v4.1_density.txt
#    (valid-pixel fraction, ~20 bytes) for each candidate.
# 3. Keep candidates whose density >= 0.95 (21 tiles on 2026-12-16; the other
#    18 candidates have density 0.013-0.915).
#
# Usage: bash discover.sh [SCRATCH_DIR]   (prints sources.tsv on stdout)
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRATCH="${1:-$(mktemp -d /tmp/arcticdem_dem_discover.XXXXXX)}"
BASE="https://pgc-opendata-dems.s3.us-west-2.amazonaws.com"
PREFIX="arcticdem/mosaics/v4.1/32m/"
mkdir -p "$SCRATCH/pages" "$SCRATCH/density"

tok=""
page=0
while :; do
  page=$((page + 1))
  args=(--data-urlencode "list-type=2" --data-urlencode "prefix=$PREFIX")
  [[ -n "$tok" ]] && args+=(--data-urlencode "continuation-token=$tok")
  curl --fail --silent --show-error --max-time 120 --retry 5 --retry-delay 5 -G "$BASE/" "${args[@]}" \
    -o "$SCRATCH/pages/p$(printf %04d "$page").xml"
  tok="$(grep -o '<NextContinuationToken>[^<]*' "$SCRATCH/pages/p$(printf %04d "$page").xml" \
    | sed 's/<NextContinuationToken>//' || true)"
  [[ -n "$tok" ]] || break
done
echo "listed $page pages" >&2

# <Contents> -> key, size, etag (plain or multipart), last_modified for the dem layer only
cat "$SCRATCH"/pages/p*.xml | tr -d '\n' | sed 's#<Contents>#\n<Contents>#g' \
  | grep '_32m_v4\.1_dem\.tif<' \
  | sed -n 's#.*<Key>\([^<]*\)</Key><LastModified>\([^<]*\)</LastModified><ETag>&quot;\([^&]*\)&quot;</ETag>.*<Size>\([0-9]*\)</Size>.*#\1\t\4\t\3\t\2#p' \
  | LC_ALL=C sort > "$SCRATCH/dem_keys.tsv"
echo "dem keys: $(wc -l < "$SCRATCH/dem_keys.tsv")" >&2

awk 'NR % 64 == 33 {print $1}' "$SCRATCH/dem_keys.tsv" | while read -r key; do
  tile="$(basename "$key" _32m_v4.1_dem.tif)"
  curl --silent --max-time 60 --retry 3 -o "$SCRATCH/density/${tile}_32m_v4.1_density.txt" \
    --fail "$BASE/${key%_dem.tif}_density.txt" || rm -f "$SCRATCH/density/${tile}_32m_v4.1_density.txt"
done

python3 -I "$RECIPE_DIR/scripts/arcticdem_dem.py" select "$SCRATCH/dem_keys.tsv" "$SCRATCH/density"
