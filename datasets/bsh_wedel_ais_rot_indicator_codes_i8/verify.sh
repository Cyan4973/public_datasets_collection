#!/usr/bin/env bash
# Independently re-derive every day sample from the downloaded logs and check
# bytes, index rows, manifest totals and non-degeneracy.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
DATASET_ID="bsh_wedel_ais_rot_indicator_codes_i8"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"
python3 -I "$SCRIPT_DIR/scripts/verify_rot.py" "$DATA_ROOT" "$SCRIPT_DIR/manifest.toml" "$SCRIPT_DIR/scripts/pinned_files.tsv"
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
