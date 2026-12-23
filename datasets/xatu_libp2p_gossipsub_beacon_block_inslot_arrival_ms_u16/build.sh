#!/usr/bin/env bash
# Build per-day in-slot beacon-block gossip arrival samples (uint16 ms after slot start) from the
# locally fetched Xatu libp2p_gossipsub_beacon_block footers and column chunks only (no network).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="xatu_libp2p_gossipsub_beacon_block_inslot_arrival_ms_u16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I -B "$REPO_ROOT/datasets/xatu_mev_relay_builder_bid_value_wei_u64/scripts/selftest_xatu_pq.py"
python3 -I -B "$RECIPE_DIR/scripts/selftest_gossip.py"

python3 -I -B "$RECIPE_DIR/scripts/xatu_gossip.py" build \
  --recipe-dir "$RECIPE_DIR" \
  --downloads "$DATA_ROOT/downloads/$DATASET_ID" \
  --data-root "$DATA_ROOT" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
