#!/usr/bin/env bash
# Decode the pinned UDS-1992 zips (local files only) into LE float32 samples.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nhtsa_vehdb_ncap_barrier_loadcell_force_f32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I -B "$RECIPE_DIR/scripts/uds1992.py"
python3 -I -B "$RECIPE_DIR/scripts/build_samples.py" \
  --data-root "$DATA_ROOT" --sources "${SOURCES_TSV:-$RECIPE_DIR/sources.tsv}" \
  --scripts-dir "$RECIPE_DIR/scripts"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
