#!/usr/bin/env bash
# Metadata-only discovery that produced sources.tsv. Not part of the
# download/build/verify path; kept to document how products were resolved.
#
# 1. Fetch the volume MD5 manifest mslccm_0xxx_261207.md5 (49,210,413 bytes;
#    Windows backslash paths, CRLF line ends). It lists every file of the MSL
#    ChemCam LIBS EDR volume with its MD5: 17,841 cl0 .dat products in 699 sol
#    directories (sol00043-sol04960).
# 2. scripts/cl0.py plan: per sol, sort its cl0 products by name (= by SCLK),
#    split them into two halves (one half when the sol has a single product)
#    -> 1,383 slots; inside each half pin up to three candidates at positions
#    floor(m/2), floor(m/6), floor(5m/6) (priority order, de-duplicated)
#    -> 3,887 candidates. No product content is probed: build.sh takes, per
#    slot, the first candidate (in priority order) passing the configuration
#    and signal rules.
# The manifest file name changes with each release (…_260730, …_261207); the
# MD5s are pinned in sources.tsv, so download.sh never needs the manifest.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${DISCOVER_DIR:-${TMPDIR:-/tmp}/nasa_pds_msl_chemcam_cl0_libs_75shot_sum_spectra_u32_discover}"
VOL="https://pds-geosciences.wustl.edu/msl/msl-m-chemcam-libs-2-edr-v1"
MD5_NAME="${MD5_NAME:-mslccm_0xxx_261207.md5}"
mkdir -p "$WORK"
cd "$WORK"

[[ -s mslccm.md5 ]] || curl -fsSL --retry 5 --speed-limit 1024 --speed-time 120 -o mslccm.md5 "$VOL/$MD5_NAME"
python3 -I "$RECIPE_DIR/scripts/cl0.py" plan --md5 mslccm.md5 --out "$RECIPE_DIR/sources.tsv"
echo "md5_manifest_sha256=$(sha256sum mslccm.md5 | cut -d' ' -f1) bytes=$(stat -c %s mslccm.md5)"
echo "sources_sha256=$(sha256sum "$RECIPE_DIR/sources.tsv" | cut -d' ' -f1)"
