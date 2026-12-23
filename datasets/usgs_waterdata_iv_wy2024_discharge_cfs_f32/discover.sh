#!/usr/bin/env bash
# One-time site discovery (already run on 2026-12-23 UTC; its output is the pinned
# sites.tsv). Not part of download.sh. Re-running may change the list.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="usgs_waterdata_iv_wy2024_discharge_cfs_f32"
RAW_DIR="$DATA_DIR/downloads/$DATASET_ID/discovery"
mkdir -p "$RAW_DIR" "$DATA_DIR/logs/$DATASET_ID"
python3 -I "$RECIPE_DIR/scripts/discover.py" --output "${1:-$RAW_DIR/sites.tsv}" \
  --raw-dir "$RAW_DIR" --max-sites "${MAX_SITES:-1400}" 2>&1 | tee "$DATA_DIR/logs/$DATASET_ID/discover.latest.log"
