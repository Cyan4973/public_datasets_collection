#!/usr/bin/env bash
# Author-time resolution of the pinned file list (see scripts/discover.py).
# Not part of the download/build/verify path: its result,
# scripts/eligible_step_files.tsv, is committed with the recipe.
# Usage: bash discover.sh [OUT_DIR]   (default: $DATA_DIR/discovery/<id>/)
set -euo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="kicad_packages3d_step_cartesian_point_x_f64"
OUT_DIR="${1:-$DATA_ROOT/discovery/$DATASET_ID}"
mkdir -p "$OUT_DIR"
python3 -I "$RECIPE_DIR/scripts/discover.py" --out-dir "$OUT_DIR"
echo "copy $OUT_DIR/eligible_step_files.tsv to $RECIPE_DIR/scripts/ to re-pin"
