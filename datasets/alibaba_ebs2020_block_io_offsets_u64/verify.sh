#!/usr/bin/env bash
# Independently re-decode the trace prefix and check every sample byte-for-byte,
# plus floors, constant-sample rejection, and manifest/index agreement.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="alibaba_ebs2020_block_io_offsets_u64"
SERIES_ID="ebs_request_offset_u64"
PREFIX_BYTES=209715200
HEAD_SHA256="189ce8a43861ef044b01c351b2e4bd6403fb3beb42361773ea8677956861d601"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/verify_ebs.py" \
  --prefix "$DATA_ROOT/downloads/$DATASET_ID/alibabaBlock2020.csv.zst.prefix_0_$((PREFIX_BYTES - 1))" \
  --manifest "$RECIPE_DIR/manifest.toml" \
  --samples-dir "$DATA_ROOT/samples/$DATASET_ID" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --data-root "$DATA_ROOT" \
  --dataset-id "$DATASET_ID" \
  --series-id "$SERIES_ID" \
  --expected-prefix-bytes "$PREFIX_BYTES" \
  --expected-head-sha256 "$HEAD_SHA256"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
