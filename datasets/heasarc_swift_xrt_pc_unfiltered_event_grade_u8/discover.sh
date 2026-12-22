#!/usr/bin/env bash
# Discovery (author phase only; download.sh never calls this).  Resolves the
# pinned selection into sources.tsv and discovery_outcomes.tsv: HEASARC TAP
# swiftmastr cross-check, the obs/2016_06/ listing, every obsid's
# xrt/event/ listing, and one small HTTP range request per
# sw<obsid>xpcw3po_uf.evt.gz header.
# Usage: bash discover.sh [extra discover.py args]
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="heasarc_swift_xrt_pc_unfiltered_event_grade_u8"
WORK="${DISCOVERY_WORK:-${DATA_ROOT}/discovery/${DATASET_ID}}"
mkdir -p "${WORK}"
export PYTHONDONTWRITEBYTECODE=1
python3 -I -B "${SCRIPT_DIR}/scripts/discover.py" --recipe "${SCRIPT_DIR}" --work "${WORK}" \
  --month 2016_06 --mjd-range 57540,57570 "$@" 2>&1 | tee "${SCRIPT_DIR}/discover.log"
