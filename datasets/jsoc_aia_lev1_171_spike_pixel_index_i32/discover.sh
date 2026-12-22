#!/usr/bin/env bash
# Author-time only: re-resolve the pinned record list (sources.tsv) from JSOC with sequential
# jsoc_info op=rs_list metadata queries (60-day chunks on the fixed 2-day grid). No segment
# downloads, no export requests. download.sh never re-pins: it only fetches what sources.tsv lists.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT_DIR="${1:-/tmp/autocollect/jsoc_aia_lev1_171_spike_pixel_index_i32/disc}"
mkdir -p "$OUT_DIR"
python3 -I "$RECIPE_DIR/scripts/discover.py" --out "$OUT_DIR/sources.tsv" --json-dir "$OUT_DIR"
echo "wrote $OUT_DIR/sources.tsv; review, then copy into $RECIPE_DIR/sources.tsv and update the pins in download.sh and manifest.toml"
