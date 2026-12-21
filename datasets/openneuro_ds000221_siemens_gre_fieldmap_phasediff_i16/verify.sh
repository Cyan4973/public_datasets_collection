#!/usr/bin/env bash
# Independently re-extract every source volume and check the emitted samples.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$REPO_ROOT/$DATA_DIR" ;; esac
CANDIDATE_ID="openneuro_ds000221_siemens_gre_fieldmap_phasediff_i16"
LOG_DIR="$DATA_DIR/logs/$CANDIDATE_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start candidate=$CANDIDATE_ID"

python3 "$RECIPE_DIR/scripts/verify_samples.py" "$RECIPE_DIR" "$DATA_DIR"

echo "[$(date -Is)] verify done candidate=$CANDIDATE_ID"
