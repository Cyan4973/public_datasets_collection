#!/usr/bin/env bash
set -euo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) BASE="$DATA_DIR" ;; *) BASE="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="objaverse_sketchfab_gltf_skin_weight0_f32"
LOG_DIR="$BASE/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"
[[ -s "$BASE/downloads/$DATASET_ID/selection.tsv" ]] || { echo "missing downloads; run download.sh first" >&2; exit 1; }
python3 -I -B "$RECIPE_DIR/scripts/build.py" "$REPO_ROOT" "$BASE"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
