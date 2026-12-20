#!/usr/bin/env bash
# Independently re-derive every sample from the archive (csv.reader-based
# implementation) and check bytes, policy, index and manifest totals.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
DATASET_ID="ncei_hpd_v2_coop_hourly_precip_hundredths_u8"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"
python3 -I "$SCRIPT_DIR/scripts/hpd_verify.py" "$DATA_ROOT" "$SCRIPT_DIR/manifest.toml"
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
