#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$REPO_ROOT"
export DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="cod_iucrdata_shelx_hkl_intensity_centi_i32"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

[[ -d "$DATA_DIR/downloads/$DATASET_ID/cif" ]] || { echo "missing downloads; run download.sh" >&2; exit 1; }
python3 -I "$RECIPE_DIR/scripts/build_samples.py" "$RECIPE_DIR"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
