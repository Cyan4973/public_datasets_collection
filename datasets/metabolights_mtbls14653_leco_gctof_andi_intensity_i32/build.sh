#!/usr/bin/env bash
# Build MTBLS14653 intensity samples from the local pinned .cdf files only (no network).
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${RECIPE_DIR}/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "${DATA_DIR}" in /*) DATA_ROOT="${DATA_DIR}" ;; *) DATA_ROOT="${REPO_ROOT}/${DATA_DIR}" ;; esac
ID="metabolights_mtbls14653_leco_gctof_andi_intensity_i32"
LOG_DIR="${DATA_ROOT}/logs/${ID}"
mkdir -p "${LOG_DIR}"
RUN_TS="$(date -u +%Y%m%dT%H%M%SZ)"
exec > >(tee "${LOG_DIR}/build.${RUN_TS}.log" "${LOG_DIR}/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=${ID}"

if [ ! -s "${DATA_ROOT}/downloads/${ID}/cdf.sha256" ]; then
  echo "FATAL: ${DATA_ROOT}/downloads/${ID}/cdf.sha256 missing; run download.sh first"; exit 1
fi

# Fresh output tree (generated data only).
rm -rf "${DATA_ROOT}/samples/${ID}" "${DATA_ROOT}/index/${ID}" "${DATA_ROOT}/filtered/${ID}"
python3 -I "${RECIPE_DIR}/scripts/build_samples.py" "${DATA_ROOT}" "${RECIPE_DIR}"
echo "[$(date -Is)] build done"
