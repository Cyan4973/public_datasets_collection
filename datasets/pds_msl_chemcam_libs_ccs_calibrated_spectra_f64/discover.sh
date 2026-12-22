#!/usr/bin/env bash
# Metadata-only discovery that produced sources.tsv. Not part of the
# download/build/verify path; kept to document how products were resolved.
#
# 1. Fetch the volume MD5 manifest mslccm_1xxx_261207.md5 (66,899,587 bytes;
#    lists every file of the MSL ChemCam LIBS RDR volume with its MD5).
#    Candidates = every data/solNNNNN/cl5_*ccs_*p3.csv (PRODUCT_TYPE
#    CHEMCAM-CCS; 31,838 in the volume) with sol >= 1418, sorted by
#    (sol, file name): 22,6xx products. Sol 1418 is where the CCOPS 3.1
#    generation starts (errata release 18; confirmed by a 601-header survey:
#    2.0 from sol 13, 2.1 from 183, 3.0 from 502, 3.1 from 1421).
#    Passive (psv), RMI (prc) and the non-calibrated cl5 *rdr* CSVs are never
#    candidates.
# 2. Split the candidates into $WINDOWS equal consecutive windows. In each
#    window, range-probe candidates (bytes 0-24575: the 17 '#' header rows and
#    the first data rows), starting at the middle of the window and wrapping,
#    skipping any observation point whose SCLK is in the accepted EDR recipe's
#    selection (datasets/nasa_pds_msl_chemcam_libs_edr_spectra_u16/sources.tsv)
#    so the two recipes never hold the same laser shots. Keep the first
#    product whose header passes scripts/ccs.py policy_reason: CCOPS 3.1,
#    CONTINUUM*/DNOISE*/MATCHEDFILTER pinned, column row = wave, shot1..shotN,
#    median, mean with N = NSHOTS, not a calibration target (TARGET
#    "Cal Target"/"CCCT" or DISTT < 1700 mm), first wavelength 240.81100.
# 3. Pin URL, size (from Content-Range), volume MD5, NSHOTS, CCOPS version,
#    TARGET and DISTT in sources.tsv.
set -euo pipefail

CANDIDATE_ID="pds_msl_chemcam_libs_ccs_calibrated_spectra_f64"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
WORK="${DISCOVER_DIR:-${TMPDIR:-/tmp}/${CANDIDATE_ID}_discover}"
VOL="https://pds-geosciences.wustl.edu/msl/msl-m-chemcam-libs-4_5-rdr-v1"
WINDOWS="${WINDOWS:-200}"
EDR_SOURCES="$REPO_ROOT/datasets/nasa_pds_msl_chemcam_libs_edr_spectra_u16/sources.tsv"
mkdir -p "$WORK/probe"
cd "$WORK"

[[ -s mslccm.md5 ]] || curl -fsSL --retry 5 --speed-limit 1024 --speed-time 120 -o mslccm.md5 "$VOL/mslccm_1xxx_261207.md5"
python3 -I "$RECIPE_DIR/scripts/ccs.py" candidates --md5 mslccm.md5 --out candidates.tsv

for round in $(seq 1 80); do
  python3 -I "$RECIPE_DIR/scripts/ccs.py" round --candidates candidates.tsv --probe-dir probe \
    --windows "$WINDOWS" --edr-sources "$EDR_SOURCES" > todo.tsv
  n=$(wc -l < todo.tsv)
  echo "round=$round probes=$n"
  [[ "$n" == 0 ]] && break
  # shellcheck disable=SC2016
  xargs -P 8 -L 1 sh -c '
    curl -fsSL --retry 5 --max-time 120 -r 0-24575 -D "probe/$1.headers" -o "probe/$1.body" "$2" || rm -f "probe/$1.body"
    true
  ' _ < todo.tsv
done

python3 -I "$RECIPE_DIR/scripts/ccs.py" finalize --candidates candidates.tsv --probe-dir probe \
  --windows "$WINDOWS" --edr-sources "$EDR_SOURCES" --out "$RECIPE_DIR/sources.tsv"
python3 -I "$RECIPE_DIR/scripts/ccs.py" survey --candidates candidates.tsv --probe-dir probe
echo "md5_manifest_sha256=$(sha256sum mslccm.md5 | cut -d' ' -f1) bytes=$(stat -c %s mslccm.md5)"
echo "sources_sha256=$(sha256sum "$RECIPE_DIR/sources.tsv" | cut -d' ' -f1)"
