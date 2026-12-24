#!/usr/bin/env bash
# Resolve scripts/plan.tsv from the 16 live yearly directory listings (Y1978..Y1993) of the
# Nimbus-7 TOMS V8 Level-3 reflectivity archive. The listing names are sorted (per year,
# years ascending) and every 5th entry is kept, starting at the first (listing index 0, 5,
# 10, ...), so the record's real gaps (1978 starts 1 Nov, 1979 power-saving off days, 1993
# ends 6 May) are followed rather than a calendar grid. Only listings are fetched here.
# Run once by the author on 2026-12-24 (5,265 files -> 1,053 planned). Re-running
# overwrites the plan and drops pinned sha256 values; download.sh only checks the plan.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BASE="https://acd-ext.gsfc.nasa.gov/anonftp/toms/nimbus7/data/reflectivity"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
for y in $(seq 1978 1993); do
  curl -fsSL --retry 5 --retry-delay 5 --max-time 120 -o "$TMP/Y$y.html" "$BASE/Y$y/"
  sleep 1
done
python3 -I "$RECIPE_DIR/scripts/toms_refl.py" plan "$TMP" > "$RECIPE_DIR/scripts/plan.tsv.tmp"
mv "$RECIPE_DIR/scripts/plan.tsv.tmp" "$RECIPE_DIR/scripts/plan.tsv"
echo "wrote $(($(wc -l < "$RECIPE_DIR/scripts/plan.tsv") - 1)) plan rows"
