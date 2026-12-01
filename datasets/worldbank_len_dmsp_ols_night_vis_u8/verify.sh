#!/usr/bin/env bash
# Verify: local files only. Re-runs the decoder self-test, then re-derives
# every sample from its pinned source COG (MD5 = pinned ETag, SHA-256 from
# download_plan.tsv) through a separate full-grid code path, requires byte
# equality with the emitted valid-pixel stream, cross-checks 24 tiles per
# segment (all four corner tiles included) with an independent bit-serial LZW
# decoder, requires exact agreement between the decoded grid resampled with
# GDAL's legacy nearest index int(0.5 + i*W/OW) and the GDAL-written 2x
# nearest-neighbour overview (IFD 1), rejects
# any non-fill value above 63, and re-checks the index fields, manifest
# totals and non-degeneracy rules (mode share <= 0.35, >= 32 distinct DN,
# >= 20M valid pixels per segment) (scripts/dmsp_cog.py verify).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="worldbank_len_dmsp_ols_night_vis_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/dmsp_cog.py" selftest
python3 -I "$RECIPE_DIR/scripts/dmsp_cog.py" verify --data-dir "$DATA_ROOT" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
