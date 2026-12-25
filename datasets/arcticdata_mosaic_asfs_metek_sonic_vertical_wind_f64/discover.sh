#!/usr/bin/env bash
# Authoring-time discovery (documentation; not part of download/build/verify).
# Fetches the three ASFS Level-1 Solr listings, then range-reads only HDF5
# metadata of the candidate station-days to resolve metek_z and pin byte ranges.
# Usage: bash discover.sh <scratch_dir>   (writes <scratch_dir>/days.tsv)
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${1:?usage: discover.sh <scratch_dir>}"
mkdir -p "$OUT/cache"
BASE="https://arcticdata.io/metacat/d1/mn/v2"
for suffix in A20C4SM1J A2CJ87M7G A2445HD46; do
  curl -fsS --max-time 120 -o "$OUT/solr_$suffix.json" \
    "$BASE/query/solr/?q=isDocumentedBy:%22doi:10.18739/$suffix%22&fl=identifier,fileName,size,checksum,obsoletedBy&rows=2000&wt=json"
done
python3 -I "$RECIPE_DIR/scripts/discover.py" --solr-dir "$OUT" --cache "$OUT/cache" --out "$OUT/days.tsv"
