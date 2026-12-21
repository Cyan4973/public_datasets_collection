#!/usr/bin/env bash
# Re-derive sources.tsv (documentation / audit only; download.sh never calls it).
#
# 1. Anonymous S3 ListObjectsV2 of s3://pgc-opendata-dems/arcticdem/mosaics/v4.1/32m/
#    with continuation tokens (28 pages on 2026-12-21); keep the 2,485
#    *_32m_v4.1_maxdate.tif keys with size, ETag (plain md5) and LastModified.
# 2. Take every 44th key of the byte-sorted list (indices 0, 44, ..., 2464:
#    57 candidates) and fetch PGC's <tile>_32m_v4.1_density.txt (valid-pixel
#    fraction) for each; keep density >= 0.65 (46 tiles on 2026-12-21).
# 3. For each kept candidate fetch the STAC item <tile>_32m_v4.1.json
#    (end_datetime = date of the newest contributing strip, used for the epoch
#    check) and the maxdate COG itself into SCRATCH (about 27 MB), decode it
#    and apply the content checks of scripts/arcticdem_maxdate.py (no tile was
#    excluded by this step on 2026-12-21).
#
# Usage: bash discover.sh [SCRATCH_DIR]   (prints sources.tsv on stdout)
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRATCH="${1:-$(mktemp -d /tmp/arcticdem_maxdate_discover.XXXXXX)}"
BASE="https://pgc-opendata-dems.s3.us-west-2.amazonaws.com"
PREFIX="arcticdem/mosaics/v4.1/32m/"
STRIDE=44
mkdir -p "$SCRATCH/pages" "$SCRATCH/density" "$SCRATCH/stac" "$SCRATCH/tiles"

tok=""
page=0
while :; do
  page=$((page + 1))
  args=(--data-urlencode "list-type=2" --data-urlencode "prefix=$PREFIX")
  [[ -n "$tok" ]] && args+=(--data-urlencode "continuation-token=$tok")
  out="$SCRATCH/pages/p$(printf %04d "$page").xml"
  curl --fail --silent --show-error --max-time 120 --retry 5 --retry-delay 5 -G "$BASE/" "${args[@]}" -o "$out"
  tok="$(grep -o '<NextContinuationToken>[^<]*' "$out" | sed 's/<NextContinuationToken>//' || true)"
  [[ -n "$tok" ]] || break
done
echo "listed $page pages" >&2

cat "$SCRATCH"/pages/p*.xml | tr -d '\n' | sed 's#<Contents>#\n<Contents>#g' \
  | sed -n 's#.*<Key>\([^<]*_32m_v4\.1_maxdate\.tif\)</Key><LastModified>\([^<]*\)</LastModified><ETag>&quot;\([0-9a-f]*\)&quot;</ETag>.*<Size>\([0-9]*\)</Size>.*#\1\t\4\t\3\t\2#p' \
  | LC_ALL=C sort > "$SCRATCH/maxdate_keys.tsv"
echo "maxdate keys: $(wc -l < "$SCRATCH/maxdate_keys.tsv")" >&2

awk -v s="$STRIDE" 'NR % s == 1 {print $1}' "$SCRATCH/maxdate_keys.tsv" | while read -r key; do
  tile="$(basename "$key" _32m_v4.1_maxdate.tif)"
  dir="${key%/*}"
  curl --silent --max-time 60 --retry 3 --fail -o "$SCRATCH/density/$tile" \
    "$BASE/$dir/${tile}_32m_v4.1_density.txt" || { rm -f "$SCRATCH/density/$tile"; continue; }
  awk '{exit !($1 >= 0.65)}' "$SCRATCH/density/$tile" || continue
  curl --silent --show-error --max-time 60 --retry 3 --fail -o "$SCRATCH/stac/$tile.json" \
    "$BASE/$dir/${tile}_32m_v4.1.json"
  curl --silent --show-error --max-time 300 --retry 3 --fail -o "$SCRATCH/tiles/${tile}_32m_v4.1_maxdate.tif" \
    "$BASE/$key"
done

python3 -I "$RECIPE_DIR/scripts/arcticdem_maxdate.py" select "$SCRATCH/maxdate_keys.tsv" \
  "$SCRATCH/density" "$SCRATCH/stac" "$SCRATCH/tiles"
