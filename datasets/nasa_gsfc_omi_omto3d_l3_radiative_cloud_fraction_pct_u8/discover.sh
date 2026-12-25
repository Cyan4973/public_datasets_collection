#!/usr/bin/env bash
# Resolve scripts/plan.tsv from the 22 live yearly directory listings (Y2004..Y2025) of the
# OMI OMTO3d Collection-4 (v004) radiative cloud fraction archive. Names are sorted by
# measurement date (years ascending) and every 3rd entry is kept, starting at the first
# (listing index 0, 3, 6, ...), so the record's real gaps (2004 starts 1 Oct, instrument /
# spacecraft outage days) are followed rather than a calendar grid. The plan stops at
# 2025-12-31, a fixed past date: Y2026 is still forward-processed in near real time (it
# held duplicate dates on 2026-12-24) and is never used. Collection3_OLD/ and the OMTO3e
# 0.25-degree files are never listed. Only listings are fetched here.
# Run once by the author on 2026-12-24 (7,704 files -> 2,568 planned). Re-running
# overwrites the plan and drops pinned sha256 values; download.sh only checks the plan.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BASE="https://acd-ext.gsfc.nasa.gov/anonftp/toms/omi/data/radiative_cloud_fraction"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
for y in $(seq 2004 2025); do
  curl -fsSL --retry 5 --retry-delay 5 --max-time 120 -o "$TMP/Y$y.html" "$BASE/Y$y/"
  sleep 1
done
python3 -I "$RECIPE_DIR/scripts/omi_rcf.py" plan "$TMP" > "$RECIPE_DIR/scripts/plan.tsv.tmp"
mv "$RECIPE_DIR/scripts/plan.tsv.tmp" "$RECIPE_DIR/scripts/plan.tsv"
echo "wrote $(($(wc -l < "$RECIPE_DIR/scripts/plan.tsv") - 1)) plan rows"
