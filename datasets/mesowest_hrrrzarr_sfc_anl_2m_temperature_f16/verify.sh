#!/usr/bin/env bash
# Independently re-derive every sample from the downloaded chunk objects (separate
# Blosc1/LZ4 decoder and tile placement), and check the index, manifest totals,
# scope, value domain and non-degeneracy.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mesowest_hrrrzarr_sfc_anl_2m_temperature_f16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"
python3 -I "$RECIPE_DIR/scripts/verify_hrrrzarr.py" "$DATA_ROOT" "$DATASET_ID" "$RECIPE_DIR/manifest.toml" "$RECIPE_DIR/scripts/plan.tsv"
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
