#!/usr/bin/env bash
# Re-derive sources.tsv (documentation / audit only; download.sh never calls it).
#
# 1. Anonymous S3 ListObjectsV2 of s3://pgc-opendata-dems/arcticdem/mosaics/v4.1/32m/
#    with continuation tokens (27,326 keys on 2026-12-16, 28 pages); keep the
#    2,485 *_32m_v4.1_count.tif keys with their size, ETag (plain md5) and
#    LastModified.
# 2. Take every 32nd key of the byte-sorted list (indices 0, 32, 64, ..., 2464:
#    78 candidates) and fetch the PGC per-tile <tile>_32m_v4.1_density.txt
#    (valid-pixel fraction, ~20 bytes) for each candidate.
# 3. Keep candidates whose density >= 0.65, i.e. at most 35% nodata/zero
#    pixels (60 tiles on 2026-12-16; the other 18 stride candidates have
#    density < 0.65; a candidate without a density.txt would also be skipped,
#    9 of the 2,485 tiles lack one but none falls on the stride).
#
# Usage: bash discover.sh [SCRATCH_DIR]   (prints sources.tsv on stdout)
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRATCH="${1:-$(mktemp -d /tmp/arcticdem_discover.XXXXXX)}"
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

# <Contents> -> key, size, etag, last_modified for the count layer only
cat "$SCRATCH"/pages/p*.xml | tr -d '\n' | sed 's#<Contents>#\n<Contents>#g' \
  | sed -n 's#.*<Key>\([^<]*_32m_v4\.1_count\.tif\)</Key><LastModified>\([^<]*\)</LastModified><ETag>&quot;\([0-9a-f]*\)&quot;</ETag>.*<Size>\([0-9]*\)</Size>.*#\1\t\4\t\3\t\2#p' \
  | LC_ALL=C sort > "$SCRATCH/count_keys.tsv"
echo "count keys: $(wc -l < "$SCRATCH/count_keys.tsv")" >&2

awk 'NR % 32 == 1 {print $1}' "$SCRATCH/count_keys.tsv" | while read -r key; do
  tile="$(basename "$key" _32m_v4.1_count.tif)"
  curl --silent --max-time 60 --retry 3 -o "$SCRATCH/density/${tile}_32m_v4.1_density.txt" \
    --fail "$BASE/${key%_count.tif}_density.txt" || rm -f "$SCRATCH/density/${tile}_32m_v4.1_density.txt"
done

python3 -I "$RECIPE_DIR/scripts/arcticdem_count.py" select "$SCRATCH/count_keys.tsv" "$SCRATCH/density"
