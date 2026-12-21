#!/usr/bin/env bash
# Independently re-derive every emitted sample from the local FITS files (own header walker, own
# checksum, byte-wise Rice decoder) and re-check the missing-value policy, index, manifest totals,
# code sets, off-disk corners, non-degeneracy and scope (21 epochs x 2 series, one regime).
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="jsoc_hmi_b720s_fulldisk_disambig_confid_codes_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"
python3 "$RECIPE_DIR/scripts/verify.py" --data-dir "$DATA_ROOT" --recipe-dir "$RECIPE_DIR"
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
