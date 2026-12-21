#!/usr/bin/env bash
# Build: decode the locally downloaded ppi_ipt / ppi_len column chunks of the 24 pinned
# CESNET-QUICEXT-25 days (no network) and write one little-endian uint16 sample per day:
#   samples/<id>/ppi_ipt_ms_u16/D<YYYYMMDD>.bin   (every flow's PPI inter-packet times in ms, flow order)
#   index/<id>/samples.jsonl, filtered/<id>/build_stats.json
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_cesnet_quicext25_ppi_inter_packet_time_ms_u16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I -B "$RECIPE_DIR/scripts/selftest_cesnet_pq.py"
python3 -I -B "$RECIPE_DIR/scripts/cesnet_ppi.py" build "$DATA_ROOT" "$RECIPE_DIR/days.tsv"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
