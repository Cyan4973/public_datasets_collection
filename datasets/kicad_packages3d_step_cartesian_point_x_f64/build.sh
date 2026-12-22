#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="kicad_packages3d_step_cartesian_point_x_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

[ -d "$DATA_ROOT/downloads/$DATASET_ID/step" ] || { echo "FATAL: missing downloads; run download.sh first" >&2; exit 1; }
[ -s "$DATA_ROOT/downloads/$DATASET_ID/LICENSE.md" ] || { echo "FATAL: missing LICENSE.md; run download.sh first" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/kicad_step_build.py" --recipe-dir "$RECIPE_DIR" --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
