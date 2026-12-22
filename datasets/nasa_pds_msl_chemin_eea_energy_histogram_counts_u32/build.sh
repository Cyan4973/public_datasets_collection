#!/usr/bin/env bash
# Decode the HISTOGRAM object (bytes 300..16683, 4096 x big-endian uint32) of
# every pinned CheMin EEA product (local files only) into one raw
# little-endian uint32 [4096] sample per product.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
[[ "$DATA_DIR" = /* ]] || DATA_DIR="$REPO_ROOT/$DATA_DIR"
CANDIDATE_ID="nasa_pds_msl_chemin_eea_energy_histogram_counts_u32"
SERIES_ID="chemin_eea_all_event_energy_histogram_u32"
LOG_DIR="$DATA_DIR/logs/$CANDIDATE_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start candidate=$CANDIDATE_ID"

python3 -I "$RECIPE_DIR/scripts/eea.py" build \
  --sources "$RECIPE_DIR/sources.tsv" \
  --download-dir "$DATA_DIR/downloads/$CANDIDATE_ID" \
  --samples-dir "$DATA_DIR/samples/$CANDIDATE_ID/$SERIES_ID" \
  --index "$DATA_DIR/index/$CANDIDATE_ID/samples.jsonl" \
  --stats "$DATA_DIR/filtered/$CANDIDATE_ID/build_summary.json" \
  --data-root "$DATA_DIR"

echo "[$(date -Is)] build done candidate=$CANDIDATE_ID"
