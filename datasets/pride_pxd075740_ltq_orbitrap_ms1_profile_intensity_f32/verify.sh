#!/usr/bin/env bash
# Independent verification: re-check all pins, re-decode every range with the
# line-streaming regex decoder (no index-offset splitting, no ElementTree), and
# compare index rows, sample SHA-256, floors, degeneracy guards and manifest totals.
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
exec > >(tee "${LOG_DIR}/verify.${RUN_TS}.log" "${LOG_DIR}/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=${ID}"
python3 -I "${SCRIPT_DIR}/scripts/ltq_ms1.py" verify --downloads "${DATA_DIR}/downloads/${ID}" --data-root "${DATA_DIR}" --manifest "${SCRIPT_DIR}/manifest.toml"
echo "[$(date -Is)] verify done"
