#!/usr/bin/env bash
# Resolve the pinned product list (sources.tsv) for the MESSENGER MLA RDR
# recipe from small metadata files only (no data tables are fetched):
#   - rdr_radr/collection_data_rdr_radr_inventory.csv (PDS4 collection
#     inventory: the 3,284 orbital science RDR tables),
#   - index/md5.tab (volume MD5 list, 2017-03-20),
#   - index/index.tab (volume index: MISSION_PHASE_NAME per product),
#   - the 50 month directory listings rdr_radr/<yyyy>/<mon>/ (served sizes).
# Scope rule: sort the inventory by product name (= time order), keep tables
# whose served size is >= 1,000,000 bytes (>= ~4,300 rows; 25 short
# tables are excluded), then take every 10th starting at position 5
# (0-based) -> 326 tables spread evenly over 2011-03 .. 2015-04.
# Writes sources.tsv next to this script. Re-running must reproduce it.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BASE="https://pds-geosciences.wustl.edu/messenger/mess-e_v_h-mla-3_4-cdr_rdr-data-v2/messmla_2101"
UA="openzl-public-datasets-mla-rdr/1.0"
CURL=(curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --max-time 300 --user-agent "$UA")
WORK="$(mktemp -d "${TMPDIR:-/tmp}/mla_rdr_discover.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT

"${CURL[@]}" -o "$WORK/inventory.csv" "$BASE/rdr_radr/collection_data_rdr_radr_inventory.csv"
"${CURL[@]}" -o "$WORK/md5.tab" "$BASE/index/md5.tab"
"${CURL[@]}" -o "$WORK/index.tab" "$BASE/index/index.tab"
mkdir -p "$WORK/listings"
for y in 2011 2012 2013 2014 2015; do
  for m in jan feb mar apr may jun jul aug sep oct nov dec; do
    if ! "${CURL[@]}" -o "$WORK/listings/$y-$m.html" "$BASE/rdr_radr/$y/$m/" 2>/dev/null; then
      rm -f "$WORK/listings/$y-$m.html"
    fi
  done
done

python3 -I "$RECIPE_DIR/scripts/discover_helper.py" --work "$WORK" --out "$RECIPE_DIR/sources.tsv" \
  --min-bytes 1000000 --stride 10 --offset 5
