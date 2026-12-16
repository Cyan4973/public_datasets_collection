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
DATASET_ID="cxc_chandra_acis_evt1_faint_phas_island_i16"
LOG_DIR="${DATA_DIR}/logs/${DATASET_ID}"
OUT="${1:-${LOG_DIR}/sources.discovered.tsv}"
VOT="${VOT:-${LOG_DIR}/chanmaster_acis_8_12ks.vot}"
export PYTHONDONTWRITEBYTECODE=1
mkdir -p "${LOG_DIR}" "$(dirname "${VOT}")"

QUERY="SELECT obsid, detector, grating, exposure, cycle, status, type, proposal FROM chanmaster WHERE status='archived' AND grating='NONE' AND (detector='ACIS-S' OR detector='ACIS-I') AND exposure BETWEEN 8000 AND 12000 AND type <> 'CAL' ORDER BY obsid"
curl -sS -f --connect-timeout 30 --max-time 300 "https://heasarc.gsfc.nasa.gov/xamin/vo/tap/sync" \
  --data-urlencode "REQUEST=doQuery" --data-urlencode "LANG=ADQL" \
  --data-urlencode "QUERY=${QUERY}" -o "${VOT}"

python3 "${SCRIPT_DIR}/scripts/discover.py" --votable "${VOT}" --out "${OUT}" "${@:2}" \
  2>&1 | tee "$(dirname "${VOT}")/discover.latest.log"
echo "wrote ${OUT}"
