#!/usr/bin/env bash
# Documentation of how days.tsv was resolved (run 2026-12-23). Not part of the
# download/build path: download.sh uses the pinned days.tsv only.
#
#   1. fetch the Apache yearly listings data-pha/2004/ .. data-pha/2017/ of the
#      PDS4 bundle cassini-mimi-inca-raw (one IPHA0_<yyyyddd>_0004.CSV + .xml
#      per day; every day has exactly one version, 0004)
#   2. scripts/select_days.py candidates: Saturn-tour products
#      (2004-183 .. 2017-257) listed at >= 2.0 MB, 60 evenly spaced slots,
#      3 successive fallbacks per slot
#   3. fetch the PDS4 label (.xml) of every candidate
#   4. scripts/select_days.py finalize: first candidate per slot whose label
#      reports >= 10,000 'sci' event records; pin the label's file_size,
#      md5_checksum, records and the label's own sha256
#
# Usage: bash discover.sh [OUT_DIR]
#   (default /tmp/autocollect/nasa_pds_cassini_mimi_inca_pha_mcp_pulse_height_u8/discover)
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${1:-/tmp/autocollect/nasa_pds_cassini_mimi_inca_pha_mcp_pulse_height_u8/discover}"
BASE="https://pds-ppi.igpp.ucla.edu/data/cassini-mimi-inca-raw/data-pha"
N_DAYS="${N_DAYS:-60}"
CHAIN=3
MIN_RECORDS=10000
mkdir -p "$OUT/listings" "$OUT/labels"
fetch() {  # url out ; PDS PPI intermittently answers 503
  curl -fsSL --retry 10 --retry-delay 5 --retry-all-errors --max-time 300 -o "$2.part" "$1"
  mv "$2.part" "$2"
}
for y in $(seq 2004 2017); do
  [ -s "$OUT/listings/$y.html" ] || fetch "$BASE/$y/" "$OUT/listings/$y.html"
done
python3 -I -B "$RECIPE_DIR/scripts/select_days.py" candidates "$OUT/listings" "$N_DAYS" "$CHAIN" > "$OUT/candidates.tsv"
while IFS=$'\t' read -r slot rank fname year; do
  lab="$OUT/labels/${fname%.CSV}.xml"
  [ -s "$lab" ] || fetch "$BASE/$year/${fname%.CSV}.xml" "$lab"
done < "$OUT/candidates.tsv"
python3 -I -B "$RECIPE_DIR/scripts/select_days.py" finalize "$OUT/candidates.tsv" "$OUT/labels" "$MIN_RECORDS" > "$OUT/days.tsv"
echo "wrote $OUT/days.tsv; compare with $RECIPE_DIR/days.tsv"
