#!/usr/bin/env bash
# Independently re-derive and check the ENC_POS|1 int32 nm samples (local files only).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="kit_radar_dmc60h_sinumerik_edge_enc_pos_x_nm_i32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
TAR_HEAD_SHA256="72dc8f515914ad08eb5ec8259f67c42f1bb5382103b6d902b7ea6fa9a7391fb5"
CD_TAIL_SHA256="959215466936ef05374976f72d653d8e6b05ee1f05009ebe5920887491be6ae5"
export PYTHONDONTWRITEBYTECODE=1
mkdir -p "$LOG_DIR" "$DATA_ROOT/filtered/$DATASET_ID"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

echo "$TAR_HEAD_SHA256  $DOWNLOAD_DIR/upstream/tar_head_0_17919.bin" | sha256sum -c --status - \
  || { echo "FATAL: tar head (license metadata) sha256 mismatch" >&2; exit 1; }
grep -q '<controlledRights>CC BY 4.0 Attribution</controlledRights>' "$DOWNLOAD_DIR/upstream/tar_head_0_17919.bin" \
  || { echo "FATAL: license metadata missing" >&2; exit 1; }
echo "$CD_TAIL_SHA256  $DOWNLOAD_DIR/upstream/data_zip_cd_tail.bin" | sha256sum -c --status - \
  || { echo "FATAL: central directory sha256 mismatch" >&2; exit 1; }
python3 -I -B "$RECIPE_DIR/scripts/selftest.py" "$DATA_ROOT/filtered/$DATASET_ID/selftest"
python3 -I -B "$RECIPE_DIR/scripts/zipcd.py" check "$DOWNLOAD_DIR/upstream/data_zip_cd_tail.bin" "$RECIPE_DIR/members.tsv"
python3 -I -B "$RECIPE_DIR/scripts/verify.py" "$DATA_ROOT" "$RECIPE_DIR"
echo "[$(date -Is)] verify done"
