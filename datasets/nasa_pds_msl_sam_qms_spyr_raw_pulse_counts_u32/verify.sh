#!/usr/bin/env bash
# Independently re-derive and check every sample of
# nasa_pds_msl_sam_qms_spyr_raw_pulse_counts_u32 (scripts/verify_qms.py does
# not import the build parser).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
[[ "$DATA_DIR" = /* ]] || DATA_DIR="$REPO_ROOT/$DATA_DIR"
CANDIDATE_ID="nasa_pds_msl_sam_qms_spyr_raw_pulse_counts_u32"
LOG_DIR="$DATA_DIR/logs/$CANDIDATE_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start candidate=$CANDIDATE_ID"

python3 -I -B "$RECIPE_DIR/scripts/verify_qms.py" "$RECIPE_DIR" "$DATA_DIR"

echo "[$(date -Is)] verify done candidate=$CANDIDATE_ID"
