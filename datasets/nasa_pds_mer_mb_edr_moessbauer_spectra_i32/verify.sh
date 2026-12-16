#!/usr/bin/env bash
# Independently re-derive every sample from the local EDR products (regex label
# reader + pad-to-int32 decoder, see scripts/verify_mb.py), byte-compare, check
# the index, the manifest totals, the shared retention policy, and reject
# constant, negative, all-zero-spectrum or below-floor output.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
[[ "$DATA_DIR" = /* ]] || DATA_DIR="$REPO_ROOT/$DATA_DIR"
CANDIDATE_ID="nasa_pds_mer_mb_edr_moessbauer_spectra_i32"
LOG_DIR="$DATA_DIR/logs/$CANDIDATE_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start candidate=$CANDIDATE_ID"

python3 -I "$RECIPE_DIR/scripts/verify_mb.py" "$RECIPE_DIR" "$DATA_DIR"

echo "[$(date -Is)] verify done candidate=$CANDIDATE_ID"
