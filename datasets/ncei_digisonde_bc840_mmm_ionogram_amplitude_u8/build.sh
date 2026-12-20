#!/usr/bin/env bash
# Local-only build: re-validate every downloaded BC840 2023 .MMM sounding
# (SHA-256 vs the download record and any sources.tsv pin, full program
# layout), then write the 12 x 30 x 128 = 46,080 native 4-bit amplitude codes
# (high nibble, height byte >> 4) of each sounding as one raw uint8 sample, plus the sample
# index and per-run statistics (skipped files, histogram, flags).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ncei_digisonde_bc840_mmm_ionogram_amplitude_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/mmm.py" selftest
python3 -I "$RECIPE_DIR/scripts/mmm.py" build \
  --sources "$RECIPE_DIR/sources.tsv" \
  --downloads "$DATA_ROOT/downloads/$DATASET_ID" \
  --samples-dir "$DATA_ROOT/samples/$DATASET_ID" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --data-root "$DATA_ROOT" \
  --dataset-id "$DATASET_ID" \
  --series-id "bc840_mmm_amplitude_u8"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
