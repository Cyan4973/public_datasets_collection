#!/usr/bin/env bash
# Build: decode the locally downloaded ppi_size / ppi_len column chunks of the 20 pinned
# CESNET-TLS-Year22 days (no network) and write one little-endian uint16 sample per day:
#   samples/<id>/ppi_size_u16/D<YYYYMMDD>.bin   (every flow's PPI payload sizes, flow order)
#   index/<id>/samples.jsonl, filtered/<id>/build_stats.json
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_cesnet_tls_year22_ppi_packet_payload_size_u16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I -B "$RECIPE_DIR/scripts/selftest_cesnet_pq.py"
python3 -I -B "$RECIPE_DIR/scripts/cesnet_ppi.py" build "$DATA_ROOT" "$RECIPE_DIR/days.tsv"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
