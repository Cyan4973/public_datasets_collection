#!/usr/bin/env bash
# Documents how sources.tsv was resolved (metadata only; not part of the
# download/build path). Fetches the NCEI BC840 2023 day-directory listing and
# every day's ionogram/ listing, takes the slot BC840_2023DDDHH0005.MMM for
# every even UT hour of every listed day, and for each slot listed at 48K does
# a 64-byte range GET: Content-Range must give exactly 49152 bytes and the
# block-0 preface must match the pinned 1.00-18.95 MHz program
# (scripts/mmm.py preface-check). Writes sources.tsv with a status per slot
# (selected / missing / listing_size_<S> / size_<N> / preface_reject:<why>).
# Listings and probes are cached in $DISCOVER_CACHE (outside the repository).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="ncei_digisonde_bc840_mmm_ionogram_amplitude_u8"
CACHE="${DISCOVER_CACHE:-${TMPDIR:-/tmp}/${DATASET_ID}_discover}"
BASE="https://data.ngdc.noaa.gov/instruments/remote-sensing/active/profilers-sounders/ionosonde/data/BC840/2023/individual"
UA="openzl-public-datasets-digisonde-mmm/1.0"
JOBS="${JOBS:-8}"
mkdir -p "$CACHE/lists" "$CACHE/probes"

[ -s "$CACHE/year.html" ] || curl -fsSL --retry 5 --max-time 120 -A "$UA" -o "$CACHE/year.html" "$BASE/"
grep -o 'href="[0-9]\{3\}/"' "$CACHE/year.html" | tr -dc '0-9\n' > "$CACHE/days.txt"
export CACHE BASE UA
xargs -P "$JOBS" -I{} sh -c '[ -s "$CACHE/lists/{}.html" ] || curl -fsSL --retry 5 --max-time 300 -A "$UA" -o "$CACHE/lists/{}.html" "$BASE/{}/ionogram/"' < "$CACHE/days.txt"

python3 -I "$RECIPE_DIR/scripts/discover_select.py" candidates \
  --year-html "$CACHE/year.html" --lists "$CACHE/lists" --out "$CACHE/candidates.tsv"

awk -F'\t' 'NR > 1 && $7 == "probe" {print $3 "\t" $4}' "$CACHE/candidates.tsv" |
  xargs -P "$JOBS" -L 1 sh -c '[ -s "$CACHE/probes/$0.bin" ] && [ -s "$CACHE/probes/$0.hdr" ] || curl -fsSL --retry 5 --max-time 60 -A "$UA" -r 0-63 -D "$CACHE/probes/$0.hdr" -o "$CACHE/probes/$0.bin" "$1"'

python3 -I "$RECIPE_DIR/scripts/discover_select.py" assemble \
  --candidates "$CACHE/candidates.tsv" --probes "$CACHE/probes" \
  --helper "$RECIPE_DIR/scripts/mmm.py" --out "$RECIPE_DIR/sources.tsv"
echo "selected: $(awk -F'\t' '$7 == "selected"' "$RECIPE_DIR/sources.tsv" | wc -l)"
