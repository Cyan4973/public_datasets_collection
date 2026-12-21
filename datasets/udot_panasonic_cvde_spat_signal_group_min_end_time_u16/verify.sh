#!/usr/bin/env bash
# Independently re-derive and check the SPaT minEndTime samples from the local
# shards (regex-tiled CSV, regex MovementState extraction, no csv/json
# modules), then check download checksums, index, stored-uint16 min/max,
# TimeMark domain, non-degeneracy and manifest totals.
# Pass --quick to skip the shard re-derivation.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="udot_panasonic_cvde_spat_signal_group_min_end_time_u16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1
mkdir -p "$LOG_DIR" "$DATA_ROOT/filtered/$DATASET_ID"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -B -I "$RECIPE_DIR/scripts/selftest.py" "$DATA_ROOT/filtered/$DATASET_ID/selftest"
python3 -B -I "$RECIPE_DIR/scripts/verify.py" "$DATA_ROOT" "$RECIPE_DIR" "$@"
echo "[$(date -Is)] verify done"
