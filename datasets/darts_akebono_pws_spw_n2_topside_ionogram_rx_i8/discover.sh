#!/usr/bin/env bash
# Re-derive sources.tsv (the pinned n2 sounding list) from the DARTS directory
# listings. Not part of the download/build path; documents how the pinned list
# was resolved (run 2026-12-21).
#   1. fetch the 14 year listings and every day listing under pub/akebono/pws/SPW/
#   2. per day, choose up to CAP evenly spaced *_n2_v01.cdf files
#   3. range-read each candidate's Gain VXR+VVR (664 bytes) and keep Gain == -20 dB
# Usage: discover.sh [WORK_DIR] [CAP]   (writes WORK_DIR/sources.tsv)
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${1:-/tmp/autocollect/darts_akebono_pws_spw_n2_topside_ionogram_rx_i8/discover}"
CAP="${2:-8}"
BASE="https://data.darts.isas.jaxa.jp/pub/akebono/pws/SPW"
PY="python3 -I -B $RECIPE_DIR/scripts/discover.py"

mkdir -p "$WORK/years" "$WORK/days" "$WORK/gain"
for y in 1989 1990 1991 1992 1993 1994 1995 1996 1997 1998 1999 2000 2001 2015; do
  [[ -s "$WORK/years/$y.html" ]] || curl -fsS --max-time 60 --retry 5 "$BASE/$y/" -o "$WORK/years/$y.html"
done

$PY days "$WORK" | while read -r dp; do
  d="${dp#*/}"
  [[ -s "$WORK/days/$d.html" ]] && continue
  printf 'url = "%s/%s/"\noutput = "%s/days/%s.html"\n' "$BASE" "$dp" "$WORK" "$d"
done > "$WORK/days.cfg"
[[ -s "$WORK/days.cfg" ]] && curl -fsS --retry 5 --retry-delay 3 --parallel --parallel-max 6 -K "$WORK/days.cfg"

$PY candidates "$WORK" "$CAP"
[[ -s "$WORK/gain_probe.cfg" ]] && curl -fsS --retry 5 --retry-delay 3 --parallel --parallel-max 6 -K "$WORK/gain_probe.cfg"
$PY finalize "$WORK" "$WORK/sources.tsv"
echo "wrote $WORK/sources.tsv"
