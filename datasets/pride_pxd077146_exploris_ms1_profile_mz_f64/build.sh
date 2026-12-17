#!/usr/bin/env bash
# Local build: decode the two pinned mzML runs into one float64 m/z sample per MS1 profile spectrum.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
DATA_DIR="${DATA_DIR:-${REPO_ROOT}/.data}"
case "${DATA_DIR}" in /*) ;; *) DATA_DIR="${REPO_ROOT}/${DATA_DIR}" ;; esac
DATA_DIR="$(mkdir -p "${DATA_DIR}" && cd "${DATA_DIR}" && pwd)"
ID="pride_pxd077146_exploris_ms1_profile_mz_f64"
LOG_DIR="${DATA_DIR}/logs/${ID}"
mkdir -p "${LOG_DIR}"
RUN_TS="$(date -u +%Y%m%dT%H%M%SZ)"
exec > >(tee "${LOG_DIR}/build.${RUN_TS}.log" "${LOG_DIR}/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=${ID}"
python3 -I "${SCRIPT_DIR}/scripts/pride_ms1_profile.py" selftest --workdir "${DATA_DIR}/filtered/${ID}/selftest"
rm -rf "${DATA_DIR}/filtered/${ID}/selftest"
python3 -I "${SCRIPT_DIR}/scripts/pride_ms1_profile.py" extract --downloads "${DATA_DIR}/downloads/${ID}" --data-root "${DATA_DIR}"
echo "[$(date -Is)] build done"
