#!/usr/bin/env bash
# Documents how selection.tsv was derived (run 2026-12-22). Not part of the
# download/build path: download.sh fetches the same listing and only compares it
# with the pinned selection.
#
#   1. fetch the fdsnws-station TA BHZ channel listing (all epochs, text)
#   2. keep empty-location epochs (location codes 01/20/00 are excluded)
#   3. merge each station's epochs when the next starts within 1 day of the
#      previous end (sensor or response swaps split epochs, not the channel)
#   4. a station-year qualifies when the merged span covers Jan 1 .. Jan 1 of
#      the next year and every overlapping epoch is 40 sps
#
# Result on 2026-12-22: listing 469,123 bytes (2,645 epochs, 1,889 stations,
# sha256 1ad48b9a68bca2e9bb2ae436add3687be7b92d73474746feaf4828a2178653f0);
# 2,566 station-years from 1,629 stations, 2005-2021.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT_DIR="${1:-/tmp/autocollect/earthscope_mustang_ta_bhz_noise_pdf_hits_u16}"
mkdir -p "$OUT_DIR"
curl --fail --silent --show-error --location -o "$OUT_DIR/ta_bhz_channels.txt" \
  "https://service.earthscope.org/fdsnws/station/1/query?net=TA&cha=BHZ&level=channel&format=text&nodata=404"
python3 -I "$RECIPE_DIR/scripts/mustang_pdf.py" select --listing "$OUT_DIR/ta_bhz_channels.txt" --out "$OUT_DIR/selection.tsv"
diff -q "$OUT_DIR/selection.tsv" "$RECIPE_DIR/selection.tsv" && echo "selection.tsv reproduced"
