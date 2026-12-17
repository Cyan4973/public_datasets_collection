#!/usr/bin/env bash
# Documentation of how datasets.tsv was resolved (not part of the
# download/build path; prints a fresh candidate table to stdout).
# 1. PANGAEA search JSON for '"Temperature measurements from" SIMBA' (104 hits
#    on 2026-12-16).
# 2. Keep titles matching exactly
#    'Temperature measurements from SIMBA-type sea ice mass balance buoy <name>'
#    or 'Temperature measurements from the sea ice mass balance SIMBA <name>'
#    (96 datasets). Excluded: the DTC 26 '... 20 s / 60 s after the heating
#    cycle' datasets (heating-induced quantity), the 2025 CONTRASTS
#    'Snow depth, sea ice thickness, and temperature ...' derived products,
#    and 'radiation station 2019R9'. The parent 'Temperature and heating-induced
#    temperature difference ...' entries are bundles, not data tables.
# 3. data_points = the 'Size: N data points' of each hit; size_bytes_at_probe =
#    Content-Length of a HEAD on '?format=textfile'.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TMP="$(mktemp -d)"
curl -fsS --max-time 120 -o "$TMP/search.json" \
  'https://www.pangaea.de/advanced/search.php?q=%22Temperature+measurements+from%22+SIMBA&count=200'
python3 -I "$RECIPE_DIR/scripts/discover.py" "$TMP/search.json"
rm -rf "$TMP"
