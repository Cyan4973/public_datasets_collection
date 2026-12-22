#!/usr/bin/env bash
# Independently re-derive every sample from householdvoltage.csv (csv module,
# Decimal ROUND_HALF_UP to 0.1 V, separate grouping/sort/dedup code) and check
# samples, index, deployment table, manifest counts, floors, degeneracy and
# the absence of MAC addresses in outputs.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dataverse_jacome_pqmea_household_mains_rms_voltage_decivolt_u16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/verify_samples.py" "$RECIPE_DIR" "$DATA_ROOT"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
