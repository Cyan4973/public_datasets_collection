#!/usr/bin/env bash
# Build one raw uint8 sample per chromosome (chr12..chr22) from the local
# StrictMask FASTA files: header and newlines removed, mask letters unchanged.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="igsr_1kg_grch38_strict_accessibility_mask_codes_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/mask_build.py" self-test
python3 -I "$RECIPE_DIR/scripts/mask_build.py" build "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
