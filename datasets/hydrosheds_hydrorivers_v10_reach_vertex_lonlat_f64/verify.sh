#!/usr/bin/env bash
# Verify: independent re-derivation (scripts/verify_hydrorivers.py does not
# import the builder). Walks each .shp through its .shx offsets, cross-checks
# the .dbf record count, de-interleaves the point blocks by array slicing and
# requires byte equality with every sample file; re-checks the 1/480-degree
# lattice (1e-8 deg), header bbox, finiteness, degeneracy (>= 1000 distinct
# lattice values, no value filling >= 80%, X != Y), the index schema and
# sha256, and the manifest sample_count / total_size_bytes per series.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hydrosheds_hydrorivers_v10_reach_vertex_lonlat_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/verify_hydrorivers.py" --data-dir "$DATA_ROOT" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
