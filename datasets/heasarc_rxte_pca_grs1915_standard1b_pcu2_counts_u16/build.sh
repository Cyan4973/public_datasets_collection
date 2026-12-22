#!/usr/bin/env bash
# Local build from the files written by download.sh; no network access.
# Emits one little-endian uint16 sample per pinned RXTE PCA Standard-1b
# FS46 file of GRS 1915+105 (XeCntPcu2 counts per 0.125 s, 128 s rows in
# stored order, rows with PCU2 off (all bins 0 or 1) dropped) plus the index.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="heasarc_rxte_pca_grs1915_standard1b_pcu2_counts_u16"
LOG_DIR="${DATA_ROOT}/logs/${DATASET_ID}"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "${LOG_DIR}"
RUN_TS="$(date -u +%Y%m%dT%H%M%SZ)"
exec > >(tee "${LOG_DIR}/build.${RUN_TS}.log" "${LOG_DIR}/build.latest.log") 2>&1
echo "[$(date -u -Is)] build start dataset=${DATASET_ID}"

python3 -I -B "${SCRIPT_DIR}/scripts/selftest.py"
python3 -I -B "${SCRIPT_DIR}/scripts/build.py" --sources "${SCRIPT_DIR}/sources.tsv" --data-dir "${DATA_ROOT}"
echo "[$(date -u -Is)] build complete"
