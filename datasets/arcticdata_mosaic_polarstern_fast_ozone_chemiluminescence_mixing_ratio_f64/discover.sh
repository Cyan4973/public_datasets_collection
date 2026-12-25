#!/usr/bin/env bash
# Regenerate the hour selection (hours.tsv) -- documentation of how the pinned
# list was resolved; download.sh does NOT run this.
#
# 1. list the 7,168 hourly merged files of merged_10Hz_turb_ship/
# 2. candidates = union of the evenly spaced sets of size 1000 and 1400 over
#    the campaign (the first pass with 1000 gave too few usable hours; a second
#    pass with 1400 was added and the probe rows of both were kept)
# 3. per candidate: one 8 KiB header range (netCDF classic header, o3 layout
#    checks, o3 begin offset) and one multi-range GET of 10 windows x 64 o3
#    values (~5 KB) spread across the hour
# 4. keep candidates with >= 560 of the 640 probed values valid (not -99999 /
#    NaN; the first window is usually inlet-lag fill), pick N_SEL evenly
#    spaced among them (time order)
# Usage: bash discover.sh [work_dir]   (writes work_dir/hours.tsv)
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${1:-/tmp/autocollect/arcticdata_mosaic_polarstern_fast_ozone_chemiluminescence_mixing_ratio_f64/discover}"
N_CANDS="${N_CANDS:-1000 1400}"
N_SEL="${N_SEL:-480}"
BASE="https://arcticdata.io/data/10.18739/A2NC5SD71/merged_10Hz_turb_ship"
UA="openzl-public-datasets-mosaic-o3/1.0"
HELPER="$RECIPE_DIR/scripts/discover.py"
mkdir -p "$WORK/rows"
export BASE UA HELPER WORK

curl -fsS -L --retry 5 --retry-delay 5 --max-time 300 --user-agent "$UA" -o "$WORK/listing.html" "$BASE/"
python3 -I "$HELPER" names "$WORK/listing.html" > "$WORK/names.txt"
echo "listed $(wc -l < "$WORK/names.txt") files"
for n in $N_CANDS; do python3 -I "$HELPER" candidates "$WORK/names.txt" "$n"; done | sort -u > "$WORK/candidates.txt"
echo "candidates $(wc -l < "$WORK/candidates.txt")"

probe_one() {
  local name="$1" d="$WORK/tmp_$1"
  [ -s "$WORK/rows/$name.tsv" ] && return 0
  mkdir -p "$d"
  curl -fsS -L --retry 5 --retry-delay 3 --retry-all-errors --max-time 120 --user-agent "$UA" \
    -r 0-8191 -D "$d/h.hdr" -o "$d/head.bin" "$BASE/$name" || { echo "header fail $name" >&2; return 0; }
  local total
  total="$(grep -i '^content-range:' "$d/h.hdr" | tail -1 | sed -E 's#.*/([0-9]+).*#\1#' | tr -d '\r')"
  local hl begin spec
  read -r hl begin spec < <(python3 -I "$HELPER" header "$d/head.bin" "$name") || { echo "header check fail $name" >&2; return 0; }
  curl -fsS -L --retry 5 --retry-delay 3 --retry-all-errors --max-time 120 --user-agent "$UA" \
    -r "$spec" -D "$d/m.hdr" -o "$d/m.bin" "$BASE/$name" || { echo "window fail $name" >&2; return 0; }
  python3 -I "$HELPER" windows "$d/m.bin" "$d/m.hdr" "$name" "$total" "$hl" "$begin" > "$WORK/rows/$name.tsv.part" \
    && mv "$WORK/rows/$name.tsv.part" "$WORK/rows/$name.tsv"
  rm -rf "$d"
}
export -f probe_one
xargs -P 8 -I{} bash -c 'probe_one "$@"' _ {} < "$WORK/candidates.txt"

{ printf 'file_name\tfile_size\theader_len\to3_begin\tvalid\tprobed\tmin\tmax\n'; cat "$WORK"/rows/*.tsv; } > "$WORK/discovery.tsv"
python3 -I "$HELPER" select "$WORK/discovery.tsv" "$N_SEL" > "$WORK/hours.tsv"
echo "wrote $WORK/hours.tsv"
