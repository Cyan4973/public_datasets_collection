#!/usr/bin/env bash
# Documentation tooling: re-resolve the pinned selection in sources.tsv.
# Not part of download/build. It only makes metadata requests (directory
# listings, HEAD requests and one small header range GET per candidate).
#
# Usage: bash discover.sh [OUT_TSV]   (default: $DATA_DIR/logs/<id>/sources.discovered.tsv)
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
DATA_DIR="${DATA_DIR:-${REPO_ROOT}/.data}"
DATASET_ID="heasarc_ixpe_gpd_l1_du2_pix_phas_track_adc_i16"
LOG_DIR="${DATA_DIR}/logs/${DATASET_ID}"
OUT="${1:-${LOG_DIR}/sources.discovered.tsv}"
export PYTHONDONTWRITEBYTECODE=1
mkdir -p "${LOG_DIR}" "$(dirname "${OUT}")"

python3 "${SCRIPT_DIR}/scripts/discover.py" --out "${OUT}" "${@:2}" 2>&1 | tee "${LOG_DIR}/discover.latest.log"
echo "wrote ${OUT}"
