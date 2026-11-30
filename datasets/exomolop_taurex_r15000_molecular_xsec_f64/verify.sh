#!/usr/bin/env bash
# Independently re-derive and check the ExoMolOP cross-section samples.
# Applies the same fill rule as build.sh (drop spectra with >50% exact zeros
# or <1,000 distinct values; NaN/Inf/negative fatal) to every source spectrum.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="exomolop_taurex_r15000_molecular_xsec_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

python3 -I -B "$RECIPE_DIR/scripts/verify_xsec.py" "$DATA_ROOT"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
