#!/usr/bin/env bash
# Re-derive sources.tsv (the pinned list of XRISM Resolve cleaned event files)
# from the HEASARC directory listings. Not part of the download/build path; it
# documents how the pinned list was resolved.
#   1. list https://heasarc.gsfc.nasa.gov/FTP/xrism/data/obs/<d>/ for d = 0..9
#   2. list every observation's resolve/event_cl/ directory (404 = no cleaned products)
#   3. keep observations whose xa<obsid>rsl_p0px1000_cl.evt.gz is public (skip
#      proprietary *.evt.gz.gpg, never substitute px5000/px0000/s0 products) and
#      between MIN_MB and MAX_MB in the listing; sort by obsid; take K evenly spaced ones at
#      indices floor((2i+1)n/(2K)); the default K=all takes every eligible file
#   4. HEAD each chosen file to pin Content-Length and Last-Modified
#   5. range-GET its first 128 KiB and screen the FITS headers (XRISM/RESOLVE,
#      OBS_ID, EVENTS PX_NORMAL BINTABLE, ITYPE unscaled 1B, NAXIS2 >= 1000);
#      failures are excluded deterministically and listed in WORK/excluded.tsv
# Usage: discover.sh [WORK_DIR] [K|all] [MIN_MB] [MAX_MB]   (writes WORK_DIR/sources.tsv)
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${1:-/tmp/autocollect/heasarc_xrism_resolve_cleaned_event_itype_grade_u8/discover}"
K="${2:-all}"
MIN_MB="${3:-0.2}"
MAX_MB="${4:-40}"
BASE="https://heasarc.gsfc.nasa.gov/FTP/xrism/data/obs"
PY="python3 -I -B $RECIPE_DIR/scripts/discover.py"

mkdir -p "$WORK/dirs" "$WORK/event_cl" "$WORK/head" "$WORK/prefix"
for d in 0 1 2 3 4 5 6 7 8 9; do
  [[ -s "$WORK/dirs/$d.html" ]] || curl -fsS --max-time 60 --retry 5 "$BASE/$d/" -o "$WORK/dirs/$d.html" || true
done

$PY obsids "$WORK" > "$WORK/obsids.txt"
while read -r op; do
  o="${op#*/}"
  [[ -e "$WORK/event_cl/$o.html" || -e "$WORK/event_cl/$o.none" ]] && continue
  printf 'url = "%s/%s/resolve/event_cl/"\noutput = "%s/event_cl/%s.html"\n' "$BASE" "$op" "$WORK" "$o"
done < "$WORK/obsids.txt" > "$WORK/event_cl.cfg"
# Observations without a resolve/event_cl/ directory return 404 and are simply absent.
if [[ -s "$WORK/event_cl.cfg" ]]; then
  curl -fsS --retry 5 --retry-delay 3 --parallel --parallel-max 8 -K "$WORK/event_cl.cfg" || true
fi
find "$WORK/event_cl" -name '*.html' -empty -delete

$PY choose "$WORK" "$K" "$MIN_MB" "$MAX_MB"
while IFS=$'\t' read -r op name _ _; do
  o="${op#*/}"
  [[ -s "$WORK/head/$o.txt" ]] || curl -fsSI --max-time 60 --retry 5 --retry-all-errors --retry-delay 3 "$BASE/$op/resolve/event_cl/$name" -o "$WORK/head/$o.txt"
  [[ -s "$WORK/prefix/$o.gz" ]] || curl -fsS --max-time 120 --retry 5 --retry-all-errors --retry-delay 3 -r 0-131071 "$BASE/$op/resolve/event_cl/$name" -o "$WORK/prefix/$o.gz"
done < "$WORK/chosen.tsv"
$PY screen "$WORK"
$PY finalize "$WORK" "$WORK/sources.tsv"
echo "wrote $WORK/sources.tsv"
