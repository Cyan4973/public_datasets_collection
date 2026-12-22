#!/usr/bin/env bash
# Verify: independently re-parse every pinned CCS product (scripts/verify_ccs.py,
# no shared code with build), byte-compare the emitted float64 samples, check
# index fields, manifest totals, non-degeneracy and float64 honesty.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
[[ "$DATA_DIR" = /* ]] || DATA_DIR="$REPO_ROOT/$DATA_DIR"
CANDIDATE_ID="pds_msl_chemcam_libs_ccs_calibrated_spectra_f64"
LOG_DIR="$DATA_DIR/logs/$CANDIDATE_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start candidate=$CANDIDATE_ID"
python3 -I "$RECIPE_DIR/scripts/verify_ccs.py" "$DATA_DIR" "$RECIPE_DIR"
echo "[$(date -Is)] verify done candidate=$CANDIDATE_ID"
