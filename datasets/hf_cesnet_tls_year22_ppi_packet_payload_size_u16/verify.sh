#!/usr/bin/env bash
# Verify: re-derive every sample from the local chunks, compare bytes and index fields, check the
# value policy (1..1460, no zeros, no clipping), reject degenerate samples, and check the manifest
# totals and repository floors. No network.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_cesnet_tls_year22_ppi_packet_payload_size_u16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I -B "$RECIPE_DIR/scripts/selftest_cesnet_pq.py"
python3 -I -B "$RECIPE_DIR/scripts/verify_ppi.py" "$DATA_ROOT" "$RECIPE_DIR"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
