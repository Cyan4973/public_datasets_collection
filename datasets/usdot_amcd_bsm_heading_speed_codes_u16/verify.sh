#!/usr/bin/env bash
# Independently re-derive and check the AMCD BSM heading / speed samples from
# the local CSVs (hand-rolled quoted-line parser, per-payload-key bucket
# relay-copy collapse, exact Decimal lattice arithmetic), then check index, files, SHA-256,
# stored-uint16 min/max, sentinel bounds, pairing, non-degeneracy and manifest
# totals. Pass --quick to skip the CSV re-derivation.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="usdot_amcd_bsm_heading_speed_codes_u16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1
mkdir -p "$LOG_DIR" "$DATA_ROOT/filtered/$DATASET_ID"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -B -I "$RECIPE_DIR/scripts/selftest.py" "$DATA_ROOT/filtered/$DATASET_ID/selftest"
python3 -B -I "$RECIPE_DIR/scripts/verify.py" "$DATA_ROOT" "$RECIPE_DIR" "$@"
echo "[$(date -Is)] verify done"
