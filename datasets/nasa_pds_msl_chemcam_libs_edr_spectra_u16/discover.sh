#!/usr/bin/env bash
# Metadata-only discovery that produced sources.tsv. Not part of the
# download/build/verify path; kept to document how products were resolved.
#
# 1. Fetch the volume MD5 manifest mslccm_0xxx_260730.md5 (47 MB, lists every
#    file of the MSL ChemCam LIBS EDR volume with its MD5). Candidates = every
#    data/solNNNNN/cl5_*.dat product, sorted by (sol directory, file name).
#    collection_data_inventory.csv is NOT used: it only lists the recent
#    releases (cl5 SCLK 764M-827M), not the whole mission.
# 2. Split the candidates into 500 equal consecutive windows. In each window
#    range-probe candidates in order (bytes 0-40959: the attached ODL label is
#    13-14 records of 2056 bytes) and keep the first whose label passes
#    scripts/ccam.py parse_label (CcamSpectra APID 140, LASER_MODE "YES",
#    DARK_SPECTRA_MODE "NONE", N_SHOTS_2_AVG 0, GAIN_NUMBER 0, one
#    CCAM_LIBS_DATA_CONTAINER of N_SHOTS x 6444 MSB_UNSIGNED_INTEGER items of
#    2 bytes, COMPLETE_CHECKSUM_PASS, ...).
# 3. Pin URL, size (FILE_RECORDS x 2056), volume MD5, shot count, data offset
#    and the SHA-256 of the label records in sources.tsv.
set -euo pipefail

CANDIDATE_ID="nasa_pds_msl_chemcam_libs_edr_spectra_u16"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${DISCOVER_DIR:-${TMPDIR:-/tmp}/${CANDIDATE_ID}_discover}"
VOL="https://pds-geosciences.wustl.edu/msl/msl-m-chemcam-libs-2-edr-v1"
WINDOWS="${WINDOWS:-500}"
mkdir -p "$WORK/probe"
cd "$WORK"

[[ -s mslccm.md5 ]] || curl -fsSL --retry 5 --speed-limit 1024 --speed-time 120 -o mslccm.md5 "$VOL/mslccm_0xxx_260730.md5"
python3 -I "$RECIPE_DIR/scripts/ccam.py" candidates --md5 mslccm.md5 --out candidates.tsv

for round in $(seq 1 60); do
  python3 -I "$RECIPE_DIR/scripts/ccam.py" round --candidates candidates.tsv --probe-dir probe --windows "$WINDOWS" > todo.tsv
  n=$(wc -l < todo.tsv)
  echo "round=$round probes=$n"
  [[ "$n" == 0 ]] && break
  # shellcheck disable=SC2016
  xargs -P 8 -L 1 sh -c '
    curl -fsSL --retry 5 --max-time 120 -r 0-40959 -o "probe/$1.hdr.part" "$2" && mv "probe/$1.hdr.part" "probe/$1.hdr"
    true
  ' _ < todo.tsv
done

python3 -I "$RECIPE_DIR/scripts/ccam.py" finalize --candidates candidates.tsv --probe-dir probe \
  --windows "$WINDOWS" --out "$RECIPE_DIR/sources.tsv"
echo "md5_manifest_sha256=$(sha256sum mslccm.md5 | cut -d' ' -f1) bytes=$(stat -c %s mslccm.md5)"
echo "sources_sha256=$(sha256sum "$RECIPE_DIR/sources.tsv" | cut -d' ' -f1)"
