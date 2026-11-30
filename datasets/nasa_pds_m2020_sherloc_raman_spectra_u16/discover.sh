#!/usr/bin/env bash
# Metadata-only discovery that produced sources.tsv (not part of the
# download/build/verify path; documents how the pinned subset was resolved).
#   1. bundle MD5 manifest  -> every data_raw ERA .CSV/.xml pair and its MD5
#   2. per-sol directory listings -> file sizes
#   3. selection (scripts/sherloc.py select): per sol, ERA products of at most
#      10,000,000 bytes in file-name order, take the middle one
#   4. fetch the selected PDS4 labels (~133 KB each) and pin the region
#      layout (records, byte offsets) into sources.tsv
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${DISCOVER_DIR:-${TMPDIR:-/tmp}/sherloc_era_discover}"
BUNDLE="https://pds-geosciences.wustl.edu/m2020/urn-nasa-pds-mars2020_sherloc"
mkdir -p "$WORK/listings" "$WORK/labels"

curl -fsSL --retry 5 -o "$WORK/bundle.md5" "$BUNDLE/urn-nasa-pds-mars2020_sherloc.md5"
grep -ia 'data_raw\\sol_[0-9]*\\SS__.*ERA__.*\.CSV' "$WORK/bundle.md5" \
  | sed -E 's/.*\\(sol_[0-9]+)\\.*/\1/' | sort -u > "$WORK/sols.txt"
while read -r sol; do
  [[ -s "$WORK/listings/$sol.html" ]] || curl -fsSL --retry 5 -o "$WORK/listings/$sol.html" "$BUNDLE/data_raw/$sol/"
done < "$WORK/sols.txt"

python3 -I "$RECIPE_DIR/scripts/sherloc.py" select --md5 "$WORK/bundle.md5" --listings "$WORK/listings" --out "$WORK/plan.tsv"

tail -n +2 "$WORK/plan.tsv" | while IFS=$'\t' read -r sol product _rest; do
  [[ -s "$WORK/labels/$product.xml" ]] || curl -fsSL --retry 5 -o "$WORK/labels/$product.xml" "$BUNDLE/data_raw/$sol/$product.xml"
done

python3 -I "$RECIPE_DIR/scripts/sherloc.py" pin --plan "$WORK/plan.tsv" --labels "$WORK/labels" --out "$RECIPE_DIR/sources.tsv"
sha256sum "$WORK/bundle.md5" "$RECIPE_DIR/sources.tsv"
