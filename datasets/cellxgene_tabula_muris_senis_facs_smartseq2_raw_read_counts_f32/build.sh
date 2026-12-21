#!/usr/bin/env bash
# Decode raw/X/data (float32 integer read counts) and raw/X/indptr (int64) of
# the 21 pinned Tabula Muris Senis FACS Smart-seq2 tissues from the locally
# fetched h5ad blocks; write one primary sample per tissue plus the sample
# index. Local files only.
set -euo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="cellxgene_tabula_muris_senis_facs_smartseq2_raw_read_counts_f32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"
export PYTHONDONTWRITEBYTECODE=1
[ -f "$DATA_ROOT/downloads/$DATASET_ID/inventory.tsv" ] || { echo "ERROR: run download.sh first" >&2; exit 1; }
python3 "$RECIPE_DIR/scripts/selftest.py"
python3 "$RECIPE_DIR/scripts/tms.py" build --data-root "$DATA_ROOT" --recipe-dir "$RECIPE_DIR"
echo "[$(date -Is)] build done"
