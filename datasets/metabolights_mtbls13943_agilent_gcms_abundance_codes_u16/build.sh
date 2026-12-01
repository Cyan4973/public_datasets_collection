#!/usr/bin/env bash
# Build MTBLS13943 samples from local data.ms member ranges only (no network).
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${RECIPE_DIR}/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "${DATA_DIR}" in /*) DATA_ROOT="${DATA_DIR}" ;; *) DATA_ROOT="${REPO_ROOT}/${DATA_DIR}" ;; esac
ID="metabolights_mtbls13943_agilent_gcms_abundance_codes_u16"
LOG_DIR="${DATA_ROOT}/logs/${ID}"
mkdir -p "${LOG_DIR}"
RUN_TS="$(date -u +%Y%m%dT%H%M%SZ)"
exec > >(tee "${LOG_DIR}/build.${RUN_TS}.log" "${LOG_DIR}/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=${ID}"

MEMBER_DIR="${DATA_ROOT}/downloads/${ID}/members"
if [ ! -s "${DATA_ROOT}/downloads/${ID}/members.sha256" ]; then
  echo "FATAL: ${DATA_ROOT}/downloads/${ID}/members.sha256 missing; run download.sh first"; exit 1
fi
( cd "${MEMBER_DIR}" && sha256sum --check --quiet ../members.sha256 )
echo "member checksums ok"

# Fresh output tree (generated data only).
rm -rf "${DATA_ROOT}/samples/${ID}" "${DATA_ROOT}/index/${ID}" "${DATA_ROOT}/filtered/${ID}"
python3 -I "${RECIPE_DIR}/scripts/build_samples.py" "${DATA_ROOT}" "${RECIPE_DIR}"
echo "[$(date -Is)] build done"
