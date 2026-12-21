#!/usr/bin/env bash
# Re-derive sources.tsv (the pinned list of XRISM Resolve pulse-record files)
# from the HEASARC directory listings. Not part of the download/build path; it
# documents how the pinned list was resolved (run 2026-12-21).
#   1. list https://heasarc.gsfc.nasa.gov/FTP/xrism/data/obs/<d>/ for d = 0..9
#   2. list every observation's resolve/event_uf/ directory
#   3. keep observations whose xa<obsid>rsl_a0pxpr_uf.evt.gz is public (skip the
#      proprietary *.evt.gz.gpg files and observations without a pxpr file) and
#      at least MIN_MB in the listing; sort by obsid; take K evenly spaced ones at
#      indices floor((2i+1)n/(2K))
#   4. HEAD each chosen file to pin Content-Length and Last-Modified
# Usage: discover.sh [WORK_DIR] [K] [MIN_MB]   (writes WORK_DIR/sources.tsv)
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${1:-/tmp/autocollect/heasarc_xrism_resolve_pulse_record_adc_i16/discover}"
K="${2:-60}"
MIN_MB="${3:-10}"
BASE="https://heasarc.gsfc.nasa.gov/FTP/xrism/data/obs"
PY="python3 -I -B $RECIPE_DIR/scripts/discover.py"

mkdir -p "$WORK/dirs" "$WORK/event_uf" "$WORK/head"
for d in 0 1 2 3 4 5 6 7 8 9; do
  [[ -s "$WORK/dirs/$d.html" ]] || curl -fsS --max-time 60 --retry 5 "$BASE/$d/" -o "$WORK/dirs/$d.html"
done

$PY obsids "$WORK" | while read -r op; do
  o="${op#*/}"
  [[ -s "$WORK/event_uf/$o.html" ]] && continue
  printf 'url = "%s/%s/resolve/event_uf/"\noutput = "%s/event_uf/%s.html"\n' "$BASE" "$op" "$WORK" "$o"
done > "$WORK/event_uf.cfg"
# Observations without a resolve/event_uf/ directory return 404 and are simply absent.
if [[ -s "$WORK/event_uf.cfg" ]]; then
  curl -fsS --retry 5 --retry-delay 3 --parallel --parallel-max 8 -K "$WORK/event_uf.cfg" || true
fi
find "$WORK/event_uf" -name '*.html' -empty -delete

$PY choose "$WORK" "$K" "$MIN_MB"
while IFS=$'\t' read -r op name _ _; do
  o="${op#*/}"
  curl -fsSI --max-time 60 --retry 5 "$BASE/$op/resolve/event_uf/$name" -o "$WORK/head/$o.txt"
done < "$WORK/chosen.tsv"
$PY finalize "$WORK" "$WORK/sources.tsv"
echo "wrote $WORK/sources.tsv"
