#!/usr/bin/env bash
# One-time discovery (already run 2026-12-24; its output is pinned in
# scripts/pages.tsv). Not part of the download/build/verify path.
#
# 1. Fetch the full cached Special:MostRevisions list of en.wikipedia.org
#    (list=querypage&qppage=Mostrevisions, 10 pages of 500, cached
#    2026-12-11T03:31:00Z, maxresults 5000, all ns 0).
# 2. Keep every 5th entry (ranks 1, 6, 11, ..., 4996 -> 1,000 entries).
# 3. Resolve those titles to page ids with prop=info (50 titles per request)
#    and drop any entry that is missing, a redirect, or not in ns 0.
# 4. Write scripts/pages.tsv: rank, pageid, mostrevisions_value, title.
#
# Usage: bash discover.sh [scratch_dir]   (default /tmp/autocollect/<id>/discover)
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="wikimedia_enwiki_article_revision_size_bytes_u32"
SCRATCH="${1:-/tmp/autocollect/$DATASET_ID/discover}"
mkdir -p "$SCRATCH"
API="https://en.wikipedia.org/w/api.php"
UA="openzl-public-datasets-collection/1.0 ($DATASET_ID; https://github.com/Cyan4973/public_datasets_collection) curl"

for off in 0 500 1000 1500 2000 2500 3000 3500 4000 4500; do
  curl -fsS --retry 5 --retry-delay 5 --compressed -A "$UA" -G "$API" \
    --data-urlencode action=query --data-urlencode list=querypage \
    --data-urlencode qppage=Mostrevisions --data-urlencode qplimit=500 \
    --data-urlencode "qpoffset=$off" --data-urlencode format=json \
    --data-urlencode formatversion=2 --data-urlencode maxlag=5 \
    -o "$SCRATCH/querypage_$off.json"
  sleep 1
done

python3 -I "$RECIPE_DIR/scripts/discover_pin.py" select "$SCRATCH" > "$SCRATCH/selected.tsv"
split -l 50 -d -a 3 "$SCRATCH/selected.tsv" "$SCRATCH/batch_"
for b in "$SCRATCH"/batch_[0-9][0-9][0-9]; do
  titles="$(cut -f3 "$b" | paste -sd '|')"
  curl -fsS --retry 5 --retry-delay 5 --compressed -A "$UA" -X POST "$API" \
    --data-urlencode action=query --data-urlencode prop=info \
    --data-urlencode "titles=$titles" --data-urlencode format=json \
    --data-urlencode formatversion=2 --data-urlencode maxlag=5 \
    -o "$b.info.json"
  sleep 1
done
python3 -I "$RECIPE_DIR/scripts/discover_pin.py" pin "$SCRATCH" > "$RECIPE_DIR/scripts/pages.tsv"
wc -l "$RECIPE_DIR/scripts/pages.tsv"
