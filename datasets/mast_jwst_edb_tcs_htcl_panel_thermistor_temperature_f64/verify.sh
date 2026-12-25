#!/usr/bin/env bash
# Independent verification: scripts/verify_check.py re-reads every downloaded
# CSV with its own csv/Decimal reader (it does not import the build modules)
# and checks samples, index, pins and manifest totals against it.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
DATA_DIR="${DATA_DIR:-${REPO_ROOT}/.data}"
DATASET_ID="mast_jwst_edb_tcs_htcl_panel_thermistor_temperature_f64"
LOG_DIR="${DATA_DIR}/logs/${DATASET_ID}"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "${LOG_DIR}"
RUN_TS="$(date -u +%Y%m%dT%H%M%SZ)"
exec > >(tee "${LOG_DIR}/verify.${RUN_TS}.log" "${LOG_DIR}/verify.latest.log") 2>&1
echo "[$(date -u -Is)] verify start dataset=${DATASET_ID}"

python3 -I "${SCRIPT_DIR}/scripts/verify_check.py" "${SCRIPT_DIR}" "${DATA_DIR}"
echo "[$(date -u -Is)] verify complete"
