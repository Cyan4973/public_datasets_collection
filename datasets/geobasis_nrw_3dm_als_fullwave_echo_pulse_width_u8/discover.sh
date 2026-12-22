#!/usr/bin/env bash
# Documents how sources.tsv was produced (authoring time, 2026-12-22). Not part
# of the download/build/verify contract; it only makes small metadata requests
# (folder listing, 110 KB metadata zip, 64 KiB header range GETs).
#
#   bash discover.sh [SCRATCH_DIR]
#
# 1. fetch the XML folder listing and 3dm_meta.zip;
# 2. apply the selection rule (scripts/nrw_tiles.py select);
# 3. range-GET the first 64 KiB of each selected tile (LAS header + VLRs);
# 4. write sources.tsv (point counts, points-by-return, creation day and
#    LASzip version from the headers; sha256 left empty until the first full
#    download records it in downloads/<id>/meta/sha256.tsv).
# The regime probes that motivated the date window (1-1.5 MB prefixes of one
# to four tiles per acquisition date, first 30,000-50,000 records decoded) are
# summarized in README.md.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRATCH="${1:-/tmp/autocollect/geobasis_nrw_3dm_als_fullwave_echo_pulse_width_u8/discover}"
BASE="https://www.opengeodata.nrw.de/produkte/geobasis/hm/3dm_l_las/3dm_l_las"
mkdir -p "$SCRATCH/probe"
curl -fsSL --max-time 300 -o "$SCRATCH/listing.xml" "$BASE/"
curl -fsSL --max-time 300 -o "$SCRATCH/3dm_meta.zip" "$BASE/3dm_meta.zip"
python3 -I "$RECIPE_DIR/scripts/nrw_tiles.py" select --listing "$SCRATCH/listing.xml" --meta "$SCRATCH/3dm_meta.zip" \
  | tee "$SCRATCH/selection.tsv"
tail -n +2 "$SCRATCH/selection.tsv" | cut -f3 | while read -r tile; do
  curl -fsSL --max-time 120 -r 0-65535 -o "$SCRATCH/probe/$tile.laz" "$BASE/$tile.laz"
done
python3 -I "$RECIPE_DIR/scripts/nrw_tiles.py" make-sources --listing "$SCRATCH/listing.xml" \
  --meta "$SCRATCH/3dm_meta.zip" --probe-dir "$SCRATCH/probe" --out "$RECIPE_DIR/sources.tsv"
