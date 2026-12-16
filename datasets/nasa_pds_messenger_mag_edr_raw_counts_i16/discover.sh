#!/usr/bin/env bash
# Documentation of how candidates.tsv was resolved (run 2026-12-15). Not part of
# the download/build path; download.sh only uses the pinned candidates.tsv.
#
#   1. fetch the volume CHECKSUMS.TXT (MD5 per file), INDEX/INDEX.TAB (target,
#      start/stop) and the PPI month listings for 2011..2015 (size class)
#   2. scripts/select_days.py slots: 24 slots evenly spaced over the eligible
#      full-day (71M) Mercury-orbit products from 2011-04-04 onward, each with
#      6 alternates (the following eligible days; preceding ones for the last slot)
#   3. fetch the PDS3 labels of all slot candidates (small text files)
#   4. scripts/select_days.py candidates: every candidate whose label shows the
#      expected 5-column layout and ROWS >= 1,725,000, ranked per slot; size
#      pinned as ROWS x 43 (FIXED_LENGTH records). download.sh keeps per slot the
#      first candidate whose table passes the full content validation.
#
# Usage: bash discover.sh [OUT_DIR]
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${1:-/tmp/autocollect/nasa_pds_messenger_mag_edr_raw_counts_i16/discover}"
BASE="https://pds-ppi.igpp.ucla.edu/data/MESS-E_V_H_SW-MAG-2-EDR-RAWDATA-V1.0"
N_DAYS="${N_DAYS:-24}"
mkdir -p "$OUT/listings" "$OUT/labels"
curl -fsSL --retry 5 --max-time 600 -o "$OUT/CHECKSUMS.TXT" "$BASE/CHECKSUMS.TXT"
curl -fsSL --retry 5 --max-time 600 -o "$OUT/INDEX.TAB" "$BASE/INDEX/INDEX.TAB"
for y in 2011 2012 2013 2014 2015; do
  curl -fsSL --retry 5 --max-time 120 "$BASE/DATA/SCIENCE_DATA/$y/" \
    | grep -o 'href="[0-9][^"]*/"' | sed 's/href="//;s/"//' > "$OUT/listings/$y.dirs"
  while read -r d; do
    curl -fsSL --retry 5 --max-time 120 -o "$OUT/listings/${y}_${d%/}.html" "$BASE/DATA/SCIENCE_DATA/$y/$d"
  done < "$OUT/listings/$y.dirs"
done
python3 -I -B "$RECIPE_DIR/scripts/select_days.py" slots "$OUT/listings" "$OUT/INDEX.TAB" "$OUT/CHECKSUMS.TXT" "$N_DAYS" > "$OUT/slots.tsv"
while IFS=$'\t' read -r slot rank pid rel md5; do
  lbl="$OUT/labels/$pid.LBL"
  [ -s "$lbl" ] || curl -fsSL --retry 5 --max-time 120 -o "$lbl" "$BASE/${rel%.TAB}.LBL"
done < "$OUT/slots.tsv"
python3 -I -B "$RECIPE_DIR/scripts/select_days.py" candidates "$OUT/slots.tsv" "$OUT/labels" > "$OUT/candidates.tsv"
echo "wrote $OUT/candidates.tsv; compare with $RECIPE_DIR/candidates.tsv"
