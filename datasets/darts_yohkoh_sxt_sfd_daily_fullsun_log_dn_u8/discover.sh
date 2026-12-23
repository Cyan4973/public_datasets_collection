#!/usr/bin/env bash
# Re-derive sources.tsv (the pinned SFD file list) from the DARTS directory
# listings of sxt_daily1/. Not part of the download/build path; documents how
# the pinned list was resolved (run 2026-12-22).
#   1. fetch the 11 year listings (1991..2001) and every month listing
#   2. sort all sfdYYYYMMDD.gif names by date, take every 7th (indices 0,7,14,..)
#      -- missing days are simply absent from the listing and so skipped
#   3. HEAD each selected file for its exact Content-Length and Last-Modified
# Usage: discover.sh [WORK_DIR]   (writes WORK_DIR/sources.tsv)
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${1:-/tmp/autocollect/darts_yohkoh_sxt_sfd_daily_fullsun_log_dn_u8/discover}"
BASE="https://data.darts.isas.jaxa.jp/pub/yohkoh/isas-origin/sxt_daily1"
PY="python3 -I -B $RECIPE_DIR/scripts/discover.py"

mkdir -p "$WORK/years" "$WORK/months" "$WORK/heads"
for y in 1991 1992 1993 1994 1995 1996 1997 1998 1999 2000 2001; do
  [[ -s "$WORK/years/$y.html" ]] || curl -fsS --max-time 60 --retry 5 "$BASE/$y/" -o "$WORK/years/$y.html"
done

$PY months "$WORK" | while read -r ym; do
  f="$WORK/months/${ym/\//}.html"
  [[ -s "$f" ]] && continue
  printf 'url = "%s/%s/"\noutput = "%s"\n' "$BASE" "$ym" "$f"
done > "$WORK/months.cfg"
[[ -s "$WORK/months.cfg" ]] && curl -fsS --retry 5 --retry-delay 3 --parallel --parallel-max 4 -K "$WORK/months.cfg"

$PY select "$WORK"
while IFS=$'\t' read -r d ym f; do
  h="$WORK/heads/$f.hdr"
  [[ -s "$h" ]] && continue
  printf 'url = "%s/%s/%s"\noutput = "%s"\n' "$BASE" "$ym" "$f" "$h"
done < "$WORK/selected.tsv" > "$WORK/heads.cfg"
[[ -s "$WORK/heads.cfg" ]] && curl -fsS -I --retry 5 --retry-delay 3 --parallel --parallel-max 4 -K "$WORK/heads.cfg"

$PY finalize "$WORK" "$WORK/sources.tsv"
echo "wrote $WORK/sources.tsv"
