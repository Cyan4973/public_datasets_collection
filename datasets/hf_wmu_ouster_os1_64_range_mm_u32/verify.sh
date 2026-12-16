#!/usr/bin/env bash
# Independently re-decode every pinned range_mm chunk, compare each scan
# byte-for-byte with its sample file, and check the index, missing-value
# policy, degeneracy guards, collection-level statistics and manifest counts.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_wmu_ouster_os1_64_range_mm_u32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/selftest_owpq.py"
python3 -I "$RECIPE_DIR/scripts/ouster_range.py" check-readme "$DATA_ROOT/downloads/$DATASET_ID/README.md"
python3 -I "$RECIPE_DIR/scripts/ouster_verify.py" "$DATA_ROOT" "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
