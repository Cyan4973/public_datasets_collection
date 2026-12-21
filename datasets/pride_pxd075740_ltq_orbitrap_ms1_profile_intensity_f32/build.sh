#!/usr/bin/env bash
# Local build: decode the 24 pinned spectrum ranges into one float32 intensity
# sample per MS1 profile spectrum (ElementTree decoder, index-offset splitting).
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
DATA_DIR="${DATA_DIR:-${REPO_ROOT}/.data}"
case "${DATA_DIR}" in /*) ;; *) DATA_DIR="${REPO_ROOT}/${DATA_DIR}" ;; esac
DATA_DIR="$(mkdir -p "${DATA_DIR}" && cd "${DATA_DIR}" && pwd)"
ID="pride_pxd075740_ltq_orbitrap_ms1_profile_intensity_f32"
LOG_DIR="${DATA_DIR}/logs/${ID}"
mkdir -p "${LOG_DIR}"
RUN_TS="$(date -u +%Y%m%dT%H%M%SZ)"
exec > >(tee "${LOG_DIR}/build.${RUN_TS}.log" "${LOG_DIR}/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=${ID}"
python3 -I "${SCRIPT_DIR}/scripts/ltq_ms1.py" selftest --workdir "${DATA_DIR}/filtered/${ID}/selftest"
rm -rf "${DATA_DIR}/filtered/${ID}/selftest"
python3 -I "${SCRIPT_DIR}/scripts/ltq_ms1.py" extract --downloads "${DATA_DIR}/downloads/${ID}" --data-root "${DATA_DIR}"
echo "[$(date -Is)] build done"
