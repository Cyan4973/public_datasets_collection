#!/usr/bin/env bash
# Independently verify the weizmann-sampl focused-transmit RF chunks from local
# files: re-resolve every chunk from the cached HDF5 metadata and the frame
# rule, re-check every dropped frame really breaks a content rule, rebuild
# 8192 random values plus one whole element trace per chunk bit by bit from
# the zstd-decompressed bit planes and compare them with the sample,
# recompute all statistics, content rules and index fields, and check the
# manifest totals and that all 29 files contribute 3 chunks.
# See README.md and scripts/verify_samples.py.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="hf_openhrf_weizmann_thyroid_focused_rf_i16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"
command -v zstd >/dev/null || { echo "FATAL: zstd not found" >&2; exit 1; }
[ -s "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" ] || { echo "FATAL: run build.sh first" >&2; exit 1; }
python3 -I -B "$RECIPE_DIR/scripts/selftest.py" > /dev/null 2>&1 || { echo "FATAL: selftest failed" >&2; exit 1; }
python3 -I -B "$RECIPE_DIR/scripts/verify_samples.py" "$RECIPE_DIR" "$DATA_ROOT"
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
