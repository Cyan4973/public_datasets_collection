#!/usr/bin/env bash
# Documents how composites.tsv was produced (run 2026-12-22); not part of the
# download/build path.  Fetches the ERDDAP time axis of SEASCAPE_8DAY_360
# (1,088 stamps, 2002-08-29 .. 2026-06-26, evenlySpaced=false) and keeps every
# 36th index 0..1080 (31 composites, ~288 days apart, so the picks drift
# through all seasons).  The stamps are copied verbatim from the axis; none are
# computed.  The payload sha256 of index 576 (2015-04-07) is pinned from a
# full-resolution probe fetched twice with identical bytes.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${WORK:-/tmp/autocollect/noaa_aoml_coastwatch_seascapes_8day_class_i8/discover}"
mkdir -p "$WORK"
curl -fsS --max-time 120 -o "$WORK/time.csv" \
  "https://cwcgom.aoml.noaa.gov/erddap/griddap/noaa_aoml_seascapes_8day_360.csv?time"
python3 -I "$RECIPE_DIR/scripts/seascapes.py" select --axis "$WORK/time.csv" \
  --out "$RECIPE_DIR/composites.tsv" \
  --pin 576=7dc1286f78364e09ff2e4d5c3418068b5aeabad7cd73f285e068e167e499941c
sha256sum "$RECIPE_DIR/composites.tsv"
