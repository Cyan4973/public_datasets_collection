#!/usr/bin/env bash
set -euo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) BASE="$DATA_DIR" ;; *) BASE="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="smithsonian_oa3d_meshsmith_gltf_triangle_index_u32"
LOG_DIR="$BASE/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"
[[ -s "$BASE/downloads/$DATASET_ID/license_check.tsv" ]] || { echo "missing downloads; run download.sh first" >&2; exit 1; }
python3 -I -B "$RECIPE_DIR/scripts/verify.py" "$RECIPE_DIR" "$BASE"
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
