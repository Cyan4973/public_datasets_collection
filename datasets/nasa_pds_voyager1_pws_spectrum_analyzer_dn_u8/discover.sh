#!/usr/bin/env bash
# Resolve the pinned day-file list (sources.tsv) for this recipe.
# Not part of the download/build path; documents how the selection was made.
#
#   bash discover.sh <scratch_dir>
#
# 1. fetch the volume MD5 manifest CHECKSUMS.TXT,
# 2. take every DATA/FULL1/T77xx..T81xx/TYYMMDD.DAT listed there,
# 3. fetch each detached .LBL (about 1 KB each) and record FILE_RECORDS,
#    START/STOP_TIME and MISSION_PHASE_NAME,
# 4. scripts/discover_select.py keeps the planetary-mission phases (everything
#    before "VOYAGER 1 INTERSTELLAR MISSION") with FILE_RECORDS >= 1000 and
#    writes sources.tsv (exact DAT size = 48 * FILE_RECORDS, upstream MD5s).
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRATCH="${1:?usage: discover.sh <scratch_dir>}"
BASE="https://pds-ppi.igpp.ucla.edu/data/VG1-J_S_SS-PWS-2-RDR-SAFULL-V1.0"
UA="openzl-public-datasets-voyager-pws-sa/1.0"
mkdir -p "$SCRATCH/lbl"
curl -fsS --max-time 300 --user-agent "$UA" -o "$SCRATCH/CHECKSUMS.TXT" "$BASE/CHECKSUMS.TXT"
grep -E '\./DATA/FULL1/T(77|78|79|80|81)[0-9]{2}_[0-9]{2}/T[0-9]{6}\.LBL$' "$SCRATCH/CHECKSUMS.TXT" \
  | awk '{sub(/^\.\/DATA\/FULL1\//, "", $2); print $2}' > "$SCRATCH/lbl_paths.txt"
echo "labels to fetch: $(wc -l < "$SCRATCH/lbl_paths.txt")"
export BASE UA SCRATCH
xargs -P 8 -I{} sh -c 'f="$SCRATCH/lbl/$(echo {} | tr / _)"; [ -s "$f" ] || curl -fsS --retry 5 --max-time 60 --user-agent "$UA" -o "$f" "$BASE/DATA/FULL1/{}"' \
  < "$SCRATCH/lbl_paths.txt"
python3 -I "$RECIPE_DIR/scripts/discover_select.py" "$SCRATCH" "$RECIPE_DIR/sources.tsv"
