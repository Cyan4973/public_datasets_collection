#!/usr/bin/env bash
# Authoring-time discovery (documentation; not part of download/build/verify).
# Lists the 2014 CAPABL package through Solr, range-GETs the first 16 KB of
# every .cdf object, parses the CDF-2 header, and regenerates files.tsv.
# Usage: bash discover.sh <scratch_dir>   (writes <scratch_dir>/files.tsv)
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${1:?usage: discover.sh <scratch_dir>}"
mkdir -p "$OUT/hdr"
BASE="https://arcticdata.io/metacat/d1/mn/v2"
curl -fsS --max-time 120 -o "$OUT/solr.json" \
  "$BASE/query/solr/?q=resourceMap:%22resource_map_doi:10.18739/A2QB9V62J%22&fl=id,fileName,size,checksum,checksumAlgorithm,obsoletedBy&rows=1000&wt=json"
python3 -I -c '
import json, sys
for d in sorted(json.load(open(sys.argv[1]))["response"]["docs"], key=lambda d: d.get("fileName", "")):
    if d.get("fileName", "").endswith(".cdf"):
        print(d["id"], d["fileName"])
' "$OUT/solr.json" | while read -r oid fn; do
  [ -s "$OUT/hdr/$fn.h" ] && continue
  code=$(curl -fsS --max-time 60 --retry 3 -r 0-16383 -o "$OUT/hdr/$fn.h" -w '%{http_code}' "$BASE/object/$oid")
  [ "$code" = "206" ] || { echo "header GET for $fn returned $code" >&2; exit 1; }
done
python3 -I "$RECIPE_DIR/scripts/discover.py" --solr "$OUT/solr.json" --headers "$OUT/hdr" --out "$OUT/files.tsv"
