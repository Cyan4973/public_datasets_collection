#!/usr/bin/env bash
# Authoring-time key resolution (not part of download/build/verify). Lists the L1 day prefixes
# within +-2 days of each PSP perihelion of encounters 6-14, range-reads FITS headers of the
# inner-telescope binned frames (see scripts/discover.py) and rewrites sources.tsv.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CACHE="${DISCOVER_CACHE:-/tmp/autocollect/psp_wispr_inner_l1_binned_dn_i32/discover}"
python3 -I "$RECIPE_DIR/scripts/discover.py" scan --cache "$CACHE"
python3 -I "$RECIPE_DIR/scripts/discover.py" select --cache "$CACHE" --out "$RECIPE_DIR/sources.tsv"
