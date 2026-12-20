#!/usr/bin/env bash
# Documentation of how pinned_series.tsv was produced (2026-12-20). Not part
# of the download/build path. Writes only to a scratch directory.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${1:-/tmp/autocollect/tcia_prostatex_dwi_adc_map_u16/discover}"
mkdir -p "$OUT"
curl --fail --silent --show-error --location --retry 5 --retry-all-errors \
  --output "$OUT/getSeries_PROSTATEx.json" \
  "https://services.cancerimagingarchive.net/nbia-api/services/v1/getSeries?Collection=PROSTATEx"
python3 -I "$RECIPE_DIR/discover.py" "$OUT/getSeries_PROSTATEx.json" "$OUT/pinned_series.tsv" "$OUT/selection_report.json"
diff -q "$OUT/pinned_series.tsv" "$RECIPE_DIR/pinned_series.tsv" && echo "selection reproduces the committed pin file"
