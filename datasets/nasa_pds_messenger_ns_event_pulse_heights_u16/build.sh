#!/usr/bin/env bash
# Decode every pinned NS_EVT daily product (local files only) into one raw
# little-endian uint16 sample per day and series: BPP prompt pulse heights and
# BPS capture pulse heights (primary), TTSP (auxiliary).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
[[ "$DATA_DIR" = /* ]] || DATA_DIR="$REPO_ROOT/$DATA_DIR"
CANDIDATE_ID="nasa_pds_messenger_ns_event_pulse_heights_u16"
LOG_DIR="$DATA_DIR/logs/$CANDIDATE_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start candidate=$CANDIDATE_ID"

python3 -I "$RECIPE_DIR/scripts/ns_evt.py" check \
  --sources "$RECIPE_DIR/sources.tsv" \
  --download-dir "$DATA_DIR/downloads/$CANDIDATE_ID"

python3 -I "$RECIPE_DIR/scripts/ns_evt.py" build \
  --sources "$RECIPE_DIR/sources.tsv" \
  --download-dir "$DATA_DIR/downloads/$CANDIDATE_ID" \
  --index "$DATA_DIR/index/$CANDIDATE_ID/samples.jsonl" \
  --stats "$DATA_DIR/filtered/$CANDIDATE_ID/build_summary.json" \
  --data-root "$DATA_DIR"

echo "[$(date -Is)] build done candidate=$CANDIDATE_ID"
