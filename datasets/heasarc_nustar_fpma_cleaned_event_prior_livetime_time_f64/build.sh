#!/usr/bin/env bash
# Local build from the files written by download.sh; no network access.
# Emits, per pinned NuSTAR FPMA mode-01 cleaned event file, one little-endian
# float64 sample of EVENTS/PRIOR and one of EVENTS/TIME (complete columns,
# table order), plus the sample index and per-file statistics.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="heasarc_nustar_fpma_cleaned_event_prior_livetime_time_f64"
LOG_DIR="${DATA_ROOT}/logs/${DATASET_ID}"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "${LOG_DIR}"
RUN_TS="$(date -u +%Y%m%dT%H%M%SZ)"
exec > >(tee "${LOG_DIR}/build.${RUN_TS}.log" "${LOG_DIR}/build.latest.log") 2>&1
echo "[$(date -u -Is)] build start dataset=${DATASET_ID}"

python3 -I "${SCRIPT_DIR}/scripts/selftest.py"
python3 -I "${SCRIPT_DIR}/scripts/build.py" --sources "${SCRIPT_DIR}/sources.tsv" --data-dir "${DATA_ROOT}"
echo "[$(date -u -Is)] build complete"
