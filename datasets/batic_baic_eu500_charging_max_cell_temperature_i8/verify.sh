#!/usr/bin/env bash
# Independently re-extract and re-parse every archive and require byte-identical
# samples, a consistent index, matching manifest totals and non-degenerate series.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="batic_baic_eu500_charging_max_cell_temperature_i8"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"
command -v bsdtar >/dev/null || { echo "FATAL: bsdtar (libarchive, RAR5 support) is required" >&2; exit 1; }
python3 -I "$RECIPE_DIR/scripts/verify.py" --data-dir "$DATA_ROOT"
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
