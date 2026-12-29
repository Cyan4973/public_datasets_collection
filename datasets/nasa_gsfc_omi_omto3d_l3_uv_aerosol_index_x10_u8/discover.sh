#!/usr/bin/env bash
# Resolve scripts/plan.tsv from the 22 live yearly directory listings (Y2004..Y2025) of the
# OMI OMTO3d Collection-4 (v004) aerosol archive. Names are sorted by measurement date
# (years ascending) and every 3rd entry is kept starting at listing index 1 (1, 4, 7, ...,
# 7702), so the day set is disjoint from the sibling RCF recipe (indices 0, 3, 6, ...; both
# archives list the same 7,704 dates). The plan stops at 2025-12-31, a fixed past date:
# Y2026 is still forward-processed in near real time and is never used. Collection3_OLD/
# and the OMTO3e 0.25-degree files are never listed. Only listings are fetched here.
# Run once by the author on 2026-12-25 (7,704 files -> 2,568 planned). Re-running
# overwrites the plan and drops any pinned sha256 values; download.sh only checks the plan.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BASE="https://acd-ext.gsfc.nasa.gov/anonftp/toms/omi/data/aerosol"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
for y in $(seq 2004 2025); do
  curl -fsSL --retry 5 --retry-delay 5 --max-time 120 -o "$TMP/Y$y.html" "$BASE/Y$y/"
  sleep 1
done
python3 -I "$RECIPE_DIR/scripts/omi_aer.py" plan "$TMP" > "$RECIPE_DIR/scripts/plan.tsv.tmp"
mv "$RECIPE_DIR/scripts/plan.tsv.tmp" "$RECIPE_DIR/scripts/plan.tsv"
echo "wrote $(($(wc -l < "$RECIPE_DIR/scripts/plan.tsv") - 1)) plan rows"
