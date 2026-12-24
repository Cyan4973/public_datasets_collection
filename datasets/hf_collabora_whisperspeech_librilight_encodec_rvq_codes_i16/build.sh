#!/usr/bin/env bash
# Walk the 100 local leading shard ranges and emit, per kept WhisperSpeech VAD
# chunk, EnCodec codebook 0 and codebook 1 as two raw little-endian int16
# samples, plus the sample index and ingest statistics. Local files only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_collabora_whisperspeech_librilight_encodec_rvq_codes_i16"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

[ -f "$DL/ranges.sha256" ] || { echo "FATAL: $DL/ranges.sha256 missing; run download.sh first" >&2; exit 1; }
(cd "$DL" && sha256sum --check --quiet ranges.sha256) \
  || { echo "FATAL: downloaded ranges differ from ranges.sha256" >&2; exit 1; }

rm -rf "$DATA_ROOT/samples/$DATASET_ID" "$DATA_ROOT/index/$DATASET_ID" "$DATA_ROOT/filtered/$DATASET_ID"
python3 -I "$RECIPE_DIR/scripts/atoks.py" build \
  --shards "$RECIPE_DIR/scripts/shards.tsv" \
  --downloads "$DL" \
  --data-root "$DATA_ROOT" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
