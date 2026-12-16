#!/usr/bin/env bash
# Dev-time resolver (not part of download/build): regenerates products.tsv
# from the pinned volume index and per-product labels. See
# scripts/discover.py for the deterministic one-product-per-month rule.
# Network: curl only (small metadata requests: INDEX.TAB 24 MB, ~100 labels,
# HEADs and 40 KB range probes).
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${WORK:-/tmp/autocollect/nasa_pds_cassini_caps_els_raw_counts_u16/discover}"
mkdir -p "$WORK"
VOL="https://pds-ppi.igpp.ucla.edu/data/CO-E_J_S_SW-CAPS-2-UNCALIBRATED-V1.0"
INDEX_MD5="0584ab8e9324f5c724d7a7a10ce514dc"
if [ ! -s "$WORK/INDEX.TAB" ] || [ "$(md5sum "$WORK/INDEX.TAB" | cut -d' ' -f1)" != "$INDEX_MD5" ]; then
  curl -fsSL --retry 5 --retry-delay 5 -o "$WORK/INDEX.TAB.part" "$VOL/INDEX/INDEX.TAB"
  mv "$WORK/INDEX.TAB.part" "$WORK/INDEX.TAB"
fi
got="$(md5sum "$WORK/INDEX.TAB" | cut -d' ' -f1)"
[ "$got" = "$INDEX_MD5" ] || { echo "FATAL: INDEX.TAB md5 $got != pinned $INDEX_MD5"; exit 1; }
python3 -I -B "$RECIPE_DIR/scripts/discover.py" --index "$WORK/INDEX.TAB" --out "$RECIPE_DIR/products.tsv"
