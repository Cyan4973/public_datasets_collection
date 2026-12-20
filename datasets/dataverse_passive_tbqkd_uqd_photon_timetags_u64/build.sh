#!/usr/bin/env bash
# Local files only: re-check the pinned dataset record and every downloaded
# file (size, MD5 or window hashes, framing, channels), decode the 9-byte
# records, and emit the time-tag word as one raw little-endian uint64 sample per
# file per station (primary: bob_timetag_u64, alice_timetag_u64) plus the
# channel byte as uint8 (auxiliary: channel_u8), with the sample index.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dataverse_passive_tbqkd_uqd_photon_timetags_u64"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TOOL="$RECIPE_DIR/scripts/tbqkd.py"
SOURCES="$RECIPE_DIR/sources.tsv"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
SAMPLES_DIR="$DATA_ROOT/samples/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR" "$DATA_ROOT/filtered/$DATASET_ID" "$DATA_ROOT/index/$DATASET_ID"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"
python3 -I "$TOOL" selftest
python3 -I "$TOOL" check-meta --sources "$SOURCES" --dataset-json "$DOWNLOAD_DIR/dataset_v2.0.json"
rm -rf "$SAMPLES_DIR"
mkdir -p "$SAMPLES_DIR"
python3 -I "$TOOL" build \
  --sources "$SOURCES" \
  --downloads "$DOWNLOAD_DIR" \
  --samples-dir "$SAMPLES_DIR" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --data-root "$DATA_ROOT"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
