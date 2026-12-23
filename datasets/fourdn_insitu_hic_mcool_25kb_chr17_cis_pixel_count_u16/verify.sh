#!/usr/bin/env bash
# Re-decode every pinned file's chr17 block from the fetched blocks, re-derive
# the cis counts with a second (dict-based) extraction, re-check each file's
# keep/skip status (overflow > 65535, hollow < 256, duplicate pixels), and
# check the kept samples byte for byte, the index rows, uint16 range,
# min/max from the stored values, no constant or duplicate samples, no
# samples for skipped files, and the manifest totals.
set -euo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="fourdn_insitu_hic_mcool_25kb_chr17_cis_pixel_count_u16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"
export PYTHONDONTWRITEBYTECODE=1
python3 "$RECIPE_DIR/scripts/fourdn_mcool_count.py" verify --data-root "$DATA_ROOT" --recipe-dir "$RECIPE_DIR"
echo "[$(date -Is)] verify done"
