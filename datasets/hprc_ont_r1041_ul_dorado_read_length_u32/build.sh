#!/usr/bin/env bash
# Build uint32 per-read molecule-length samples (one per flowcell) from the
# locally downloaded dorado summaries. Uses only local files.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hprc_ont_r1041_ul_dorado_read_length_u32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"
[[ -f "$DATA_ROOT/downloads/$DATASET_ID/download_inventory.tsv" ]] \
  || { echo "missing download_inventory.tsv: run download.sh first" >&2; exit 1; }
python3 -I -B "$RECIPE_DIR/scripts/build_lengths.py" "$DATA_ROOT" "$RECIPE_DIR"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
