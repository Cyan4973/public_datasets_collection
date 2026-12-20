#!/usr/bin/env bash
# Local build from the files written by download.sh; no network access.
# Emits one little-endian float64 sample per pinned Swift XRT PC w3 cleaned
# event file (complete EVENTS/TIME column, table order) plus the index.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="heasarc_swift_xrt_pc_cleaned_event_frame_time_f64"
LOG_DIR="${DATA_ROOT}/logs/${DATASET_ID}"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "${LOG_DIR}"
RUN_TS="$(date -u +%Y%m%dT%H%M%SZ)"
exec > >(tee "${LOG_DIR}/build.${RUN_TS}.log" "${LOG_DIR}/build.latest.log") 2>&1
echo "[$(date -u -Is)] build start dataset=${DATASET_ID}"

python3 -I "${SCRIPT_DIR}/scripts/selftest.py"
python3 -I "${SCRIPT_DIR}/scripts/build.py" --sources "${SCRIPT_DIR}/sources.tsv" --data-dir "${DATA_ROOT}"
echo "[$(date -u -Is)] build complete"
