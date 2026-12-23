#!/usr/bin/env bash
# Build int32 nm samples of the measured X-axis encoder position (ENC_POS|1)
# from the local range-fetched hfdata.csv members only (no network).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="kit_radar_dmc60h_sinumerik_edge_enc_pos_x_nm_i32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1
mkdir -p "$LOG_DIR" "$DATA_ROOT/filtered/$DATASET_ID"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I -B "$RECIPE_DIR/scripts/selftest.py" "$DATA_ROOT/filtered/$DATASET_ID/selftest"
python3 -I -B "$RECIPE_DIR/scripts/zipcd.py" check "$DOWNLOAD_DIR/upstream/data_zip_cd_tail.bin" "$RECIPE_DIR/members.tsv"
n=$(find "$DOWNLOAD_DIR/members" -maxdepth 1 -name '*.member' 2>/dev/null | wc -l)
[[ "$n" == 31 ]] || { echo "FATAL: expected 31 members, found $n; run download.sh" >&2; exit 1; }
python3 -I -B "$RECIPE_DIR/scripts/build.py" "$DATA_ROOT" "$RECIPE_DIR"
echo "[$(date -Is)] build done"
