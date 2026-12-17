#!/usr/bin/env bash
# Resolve the pinned frame list (sources.tsv) for this recipe.
# Not part of the download/build path; documents how the selection was made.
#
#   bash discover.sh <scratch_dir>
#
# 1. fetch the Neptune volume's CHECKSUMS.TXT (MD5 manifest) and INDEX/INDEX.TAB,
# 2. take every INDEX.TAB row whose FILE_SPECIFICATION_NAME is under /DATA/
#    (153 high-rate frames; the volume has no SPICE/GEOMETRY rows mixed in, but
#    the filter is kept for symmetry with the Uranus volume),
# 3. fetch each detached .LBL (~30 KB) and the 28-byte header of each .DAT
#    (one range GET), and
# 4. scripts/discover_select.py checks label + header (VG2, CENTER_FREQUENCY
#    921600/614400/614400/307200 Hz, 200 kHz, MISSION_PHASE_NAME "NEPTUNE
#    ENCOUNTER", pointers 1/29/640029) and writes sources.tsv with the DAT size
#    (always 1,280,028) and the upstream MD5s of DAT and LBL.
#
# The Uranus volume (VG2-U-PRA-2-RDR-HIGHRATE-60MS-V1.0) is deliberately not
# used: its labels state that real-time commands set frequencies/bandwidths
# other than the header values and that the true values were never folded in.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRATCH="${1:?usage: discover.sh <scratch_dir>}"
BASE="https://pds-ppi.igpp.ucla.edu/data/VG2-N-PRA-2-RDR-HIGHRATE-60MS-V1.0"
UA="openzl-public-datasets-voyager-pra/1.0"
mkdir -p "$SCRATCH/lbl" "$SCRATCH/hdr"
curl -fsS --max-time 300 --user-agent "$UA" -o "$SCRATCH/CHECKSUMS.TXT" "$BASE/CHECKSUMS.TXT"
curl -fsS --max-time 300 --user-agent "$UA" -o "$SCRATCH/INDEX.TAB" "$BASE/INDEX/INDEX.TAB"
awk -F',' '$2 ~ /\/DATA\// {gsub(/[" ]/, "", $2); sub(/^\//, "", $2); sub(/\.LBL$/, "", $2); print $2}' \
  "$SCRATCH/INDEX.TAB" | sort > "$SCRATCH/stems.txt"
echo "frames listed: $(wc -l < "$SCRATCH/stems.txt")"
export BASE UA SCRATCH
xargs -P 8 -I{} sh -c '
  n=$(basename {})
  [ -s "$SCRATCH/lbl/$n.LBL" ] || curl -fsS --retry 5 --max-time 60 --user-agent "$UA" -o "$SCRATCH/lbl/$n.LBL" "$BASE/{}.LBL"
  [ -s "$SCRATCH/hdr/$n.hdr" ] || curl -fsS --retry 5 --max-time 60 --user-agent "$UA" -r 0-27 -o "$SCRATCH/hdr/$n.hdr" "$BASE/{}.DAT"
' < "$SCRATCH/stems.txt"
python3 -I "$RECIPE_DIR/scripts/discover_select.py" "$SCRATCH" "$RECIPE_DIR/sources.tsv"
