#!/usr/bin/env bash
# Discovery (author phase only; download.sh never calls this).  Resolves the
# pinned selection into sources.tsv and discovery_outcomes.tsv: HEASARC TAP
# xtemaster (archived GRS 1915+105 obsids), every obsid's pca/ listing, and
# one small HTTP range request per FS46_*.gz header.
# Usage: bash discover.sh [extra discover.py args]
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="heasarc_rxte_pca_grs1915_standard1b_pcu2_counts_u16"
WORK="${DISCOVERY_WORK:-${DATA_ROOT}/discovery/${DATASET_ID}}"
mkdir -p "${WORK}"
export PYTHONDONTWRITEBYTECODE=1
python3 -I -B "${SCRIPT_DIR}/scripts/discover.py" --recipe "${SCRIPT_DIR}" --work "${WORK}" "$@" \
  2>&1 | tee "${SCRIPT_DIR}/discover.log"
