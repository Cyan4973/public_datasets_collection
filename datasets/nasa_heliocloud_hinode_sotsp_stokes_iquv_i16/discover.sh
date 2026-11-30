#!/usr/bin/env bash
# Authoring-time map/key resolution (not part of download/build/verify). Lists every
# level1hao day prefix 2006-11..2023-12 once, sizes maps from the HAO stksimg.save object,
# reads first/last slit headers of candidate maps, then deep-checks the preferred maps and
# rewrites sources.tsv and select_report.json. Network: curl only. ~12 minutes.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CACHE="${DISCOVER_CACHE:-/tmp/autocollect/nasa_heliocloud_hinode_sotsp_stokes_iquv_i16/discover}"
python3 -I "$RECIPE_DIR/scripts/discover.py" scan --cache "$CACHE"
python3 -I "$RECIPE_DIR/scripts/discover.py" headers --cache "$CACHE" --min-steps 30 --max-steps 260
python3 -I "$RECIPE_DIR/scripts/discover.py" select --cache "$CACHE" --out "$RECIPE_DIR/sources.tsv"
cp "$CACHE/select_report.json" "$RECIPE_DIR/select_report.json"
