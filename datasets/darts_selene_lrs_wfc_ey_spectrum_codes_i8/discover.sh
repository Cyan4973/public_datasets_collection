#!/usr/bin/env bash
# Re-derive sources.tsv (the pinned CDF list) from the DARTS directory
# listings. Not part of the download/build path; documents how the pinned list
# was resolved (run 2026-12-23).
#   1. fetch the dataset root listing (410 day directories 20071029..20090610)
#   2. take the day directories in the Ey/Mode-30 window 20071201..20080910
#      (267 days) and choose K=80 evenly spaced days
#   3. fetch each chosen day's data/ listing and HEAD every listed CDF for its
#      exact size
# Usage: discover.sh [WORK_DIR]   (writes WORK_DIR/sources.tsv)
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${1:-/tmp/autocollect/darts_selene_lrs_wfc_ey_spectrum_codes_i8/discover}"
FIRST=20071201
LAST=20080910
K=80
BASE="https://data.darts.isas.jaxa.jp/pub/pds3/sln-l-lrs-4-wfc-spectrum-v1.0"
PY="python3 -I -B $RECIPE_DIR/scripts/discover.py"

mkdir -p "$WORK/days" "$WORK/heads"
[[ -s "$WORK/root.html" ]] || curl -fsS --max-time 60 --retry 5 "$BASE/" -o "$WORK/root.html"

$PY days "$WORK" "$FIRST" "$LAST" "$K" | while read -r d; do
  [[ -s "$WORK/days/$d.html" ]] && continue
  printf 'url = "%s/%s/data/"\noutput = "%s/days/%s.html"\n' "$BASE" "$d" "$WORK" "$d"
done > "$WORK/days.cfg"
[[ -s "$WORK/days.cfg" ]] && curl -fsS --retry 5 --retry-delay 3 --parallel --parallel-max 4 -K "$WORK/days.cfg"

$PY heads "$WORK"
[[ -s "$WORK/heads.cfg" ]] && curl -fsS -I --retry 5 --retry-delay 3 --parallel --parallel-max 4 -K "$WORK/heads.cfg"
$PY finalize "$WORK" "$WORK/sources.tsv"
echo "wrote $WORK/sources.tsv"
