#!/usr/bin/env bash
# Metadata-only discovery that produced sources.tsv and segments.tsv.
# Not part of the acceptance path: download.sh uses the
# committed pins. Transfers: two directory listings (~160 KB), and per kernel
# its DAF file record, summary records, segment trailers and PDS label (a few
# KB each).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
DATA_DIR="${DATA_DIR:-${REPO_ROOT}/.data}"
DATASET_ID="naif_msl_m2020_rsm_mast_gimbal_quaternion_f64"
OUT_DIR="${DATA_DIR}/discovery/${DATASET_ID}"
LOG_DIR="${DATA_DIR}/logs/${DATASET_ID}"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "${OUT_DIR}" "${LOG_DIR}"
RUN_TS="$(date -u +%Y%m%dT%H%M%SZ)"
exec > >(tee "${LOG_DIR}/discover.${RUN_TS}.log" "${LOG_DIR}/discover.latest.log") 2>&1
echo "[$(date -u -Is)] discovery start dataset=${DATASET_ID}"

fetch_listing() {
  curl -sS -f -L --retry 5 --retry-delay 3 --max-time 300 --max-filesize 20000000 -o "$2.part" "$1"
  mv "$2.part" "$2"
}
fetch_listing "https://naif.jpl.nasa.gov/pub/naif/pds/data/msl-m-spice-6-v1.0/mslsp_1000/data/ck/" "${OUT_DIR}/msl_ck_listing.html"
fetch_listing "https://naif.jpl.nasa.gov/pub/naif/pds/pds4/mars2020/mars2020_spice/spice_kernels/ck/" "${OUT_DIR}/m2020_ck_listing.html"

python3 "${SCRIPT_DIR}/scripts/discover.py" \
  --msl-listing "${OUT_DIR}/msl_ck_listing.html" \
  --m2020-listing "${OUT_DIR}/m2020_ck_listing.html" \
  --out-dir "${OUT_DIR}"

echo "discovered selection in ${OUT_DIR} (compare with ${SCRIPT_DIR}/sources.tsv and segments.tsv;"
echo "the sha256 column is pinned from realized downloads and is '-' in fresh discovery output)"
