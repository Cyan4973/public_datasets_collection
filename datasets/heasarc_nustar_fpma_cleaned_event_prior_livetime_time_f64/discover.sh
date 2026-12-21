#!/usr/bin/env bash
# Discovery (author phase only; download.sh never calls this).  Resolves the
# pinned selection into sources.tsv: HEASARC TAP numaster rows (obsid, start
# time, software_version, status, observation_mode) and one small HTTP range
# request per candidate nu<obsid>A01_cl.evt.gz header.
# Usage: bash discover.sh [extra discover.py args]
# Writes sources.tsv next to this script and candidates.tsv / numaster.txt
# under $DATA_DIR/discovery/<id>/.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="heasarc_nustar_fpma_cleaned_event_prior_livetime_time_f64"
LOG_DIR="${DATA_ROOT}/logs/${DATASET_ID}"
export PYTHONDONTWRITEBYTECODE=1
mkdir -p "${LOG_DIR}"
exec > >(tee "${LOG_DIR}/discover.latest.log") 2>&1
python3 -I "${SCRIPT_DIR}/scripts/discover.py" --recipe "${SCRIPT_DIR}" \
  --work "${DATA_ROOT}/discovery/${DATASET_ID}" --target-bytes 150000000 "$@"
