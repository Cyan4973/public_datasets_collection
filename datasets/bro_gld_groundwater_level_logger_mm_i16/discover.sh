#!/usr/bin/env bash
# Documents how sources.tsv was resolved (run once at authoring time,
# 2026-12-20). NOT part of download/build/verify; download.sh only reads the
# pinned sources.tsv.
#
# 1. Walk the PDOK OGC API gm_gld collection by cursor ('next' links,
#    limit=1000, no offset paging) for MAX_PAGES pages (snapshot 2026-12-20
#    15:35-15:37 UTC: 120 pages, 120,000 dossiers, bro_id up to
#    GLD000000159000).
# 2. scripts/discover.py pool  -> 63,959 candidates (>= 2 observations, not
#    under review, research span >= 548 days), ordered by sha256(bro_id)
#    (pool.tsv sha256 d89c0b85...306c0d).
# 3. scripts/discover.py probe -> per candidate: observationsSummary, total
#    'reguliereMeting'/'volledigBeoordeeld' days >= 365, then a 2-day TVP
#    window of the longest assessed observation must show >= 12 points with
#    median spacing 45..75 min; <= 6 dossiers per delivering party; stop at
#    320 accepted (3,171 pool rows walked, 2,256 probed: 320 accepted, 1,310
#    too little assessed data, 625 not hourly).
# Usage: WORK=/tmp/somewhere bash discover.sh
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${WORK:-/tmp/autocollect/bro_gld_groundwater_level_logger_mm_i16}"
MAX_PAGES="${MAX_PAGES:-120}"
TARGET="${TARGET:-320}"
mkdir -p "$WORK/pages"
cd "$WORK"

url='https://api.pdok.nl/tno/bro-grondwatermonitoring-in-samenhang-karakteristieken/ogc/v1/collections/gm_gld/items?f=json&limit=1000'
n=0
while [[ -n "$url" && $n -lt $MAX_PAGES ]]; do
  n=$((n + 1))
  f="pages/p$(printf %03d $n).json"
  [[ -s "$f" ]] || curl -sS -f --retry 3 --max-time 180 -o "$f" "$url"
  url="$(python3 -I -c 'import json,sys; d=json.load(open(sys.argv[1])); print(next((l["href"] for l in d["links"] if l["rel"]=="next"), ""))' "$f")"
done
echo "pages=$n"

python3 -I "$RECIPE_DIR/scripts/discover.py" pool pages pool.tsv
sha256sum pool.tsv
python3 -I "$RECIPE_DIR/scripts/discover.py" probe pool.tsv cache sources.tsv "$TARGET"
sha256sum sources.tsv "$RECIPE_DIR/sources.tsv"
