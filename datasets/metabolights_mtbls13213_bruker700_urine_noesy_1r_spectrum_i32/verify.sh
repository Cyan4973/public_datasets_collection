#!/usr/bin/env bash
# Independently re-derive and check MTBLS13213 samples, index and manifest totals.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${RECIPE_DIR}/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "${DATA_DIR}" in /*) DATA_ROOT="${DATA_DIR}" ;; *) DATA_ROOT="${REPO_ROOT}/${DATA_DIR}" ;; esac
ID="metabolights_mtbls13213_bruker700_urine_noesy_1r_spectrum_i32"
LOG_DIR="${DATA_ROOT}/logs/${ID}"
mkdir -p "${LOG_DIR}"
RUN_TS="$(date -u +%Y%m%dT%H%M%SZ)"
exec > >(tee "${LOG_DIR}/verify.${RUN_TS}.log" "${LOG_DIR}/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=${ID}"
python3 -I "${RECIPE_DIR}/scripts/verify_samples.py" "${DATA_ROOT}" "${RECIPE_DIR}"
echo "[$(date -Is)] verify done"
