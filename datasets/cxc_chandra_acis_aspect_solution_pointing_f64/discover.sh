#!/usr/bin/env bash
# Documentation tooling: re-resolve the pinned selection in sources.tsv.
# Not part of download/build; it only makes metadata requests (one TAP query,
# directory listings, HEAD requests and small header range GETs).
#
# Usage: bash discover.sh [OUT_TSV]   (default: $DATA_DIR/logs/<id>/sources.discovered.tsv)
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
DATA_DIR="${DATA_DIR:-${REPO_ROOT}/.data}"
DATASET_ID="cxc_chandra_acis_aspect_solution_pointing_f64"
LOG_DIR="${DATA_DIR}/logs/${DATASET_ID}"
OUT="${1:-${LOG_DIR}/sources.discovered.tsv}"
N_OBSIDS="${N_OBSIDS:-100}"
export PYTHONDONTWRITEBYTECODE=1
mkdir -p "${LOG_DIR}"

QUERY="SELECT obsid, detector, grating, exposure, cycle, status, name FROM chanmaster WHERE status='archived' AND detector='ACIS-S' AND grating='NONE' AND exposure BETWEEN 20000 AND 60000 AND cycle=20 ORDER BY obsid"
VOT="${LOG_DIR}/chanmaster_cycle20_acis_s.vot"
curl -sS -f --connect-timeout 30 --max-time 300 "https://heasarc.gsfc.nasa.gov/xamin/vo/tap/sync" \
  --data-urlencode "REQUEST=doQuery" --data-urlencode "LANG=ADQL" \
  --data-urlencode "QUERY=${QUERY}" -o "${VOT}"

python3 "${SCRIPT_DIR}/scripts/discover.py" --votable "${VOT}" --n "${N_OBSIDS}" --out "${OUT}" \
  2>&1 | tee "${LOG_DIR}/discover.latest.log"
echo "wrote ${OUT}"
