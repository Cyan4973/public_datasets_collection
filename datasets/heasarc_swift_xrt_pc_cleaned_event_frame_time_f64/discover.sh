#!/usr/bin/env bash
# Discovery (author phase only; download.sh never calls this).  Resolves the
# pinned selection into sources.tsv: HEASARC TAP swiftmastr rows (obsid,
# start_time, xrt_expo_pc, processing_version), monthly obs/YYYY_MM/
# listings, and one small HTTP range request per candidate file header.
# Usage: bash discover.sh [extra discover.py args]
# Writes sources.tsv next to this script and candidates.tsv / swiftmastr.txt
# under $DATA_DIR/discovery/<id>/.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="heasarc_swift_xrt_pc_cleaned_event_frame_time_f64"
LOG_DIR="${DATA_ROOT}/logs/${DATASET_ID}"
mkdir -p "${LOG_DIR}"
exec > >(tee "${LOG_DIR}/discover.latest.log") 2>&1
python3 -I "${SCRIPT_DIR}/scripts/discover.py" --recipe "${SCRIPT_DIR}" \
  --work "${DATA_ROOT}/discovery/${DATASET_ID}" --first-month 2025_01 --last-month 2025_12 \
  --target-bytes 120000000 "$@"
