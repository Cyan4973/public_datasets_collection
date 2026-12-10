#!/usr/bin/env bash
# Decode the IMAGE object (bytes 300..349499) of every pinned CheMin EDA
# product (local files only) into one raw uint8 [582, 600] sample per product.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
[[ "$DATA_DIR" = /* ]] || DATA_DIR="$REPO_ROOT/$DATA_DIR"
CANDIDATE_ID="nasa_pds_msl_chemin_eda_xrd_photon_count_maps_u8"
SERIES_ID="chemin_eda_coka_photon_count_map_u8"
LOG_DIR="$DATA_DIR/logs/$CANDIDATE_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start candidate=$CANDIDATE_ID"

python3 -I "$RECIPE_DIR/scripts/chemin.py" build \
  --sources "$RECIPE_DIR/sources.tsv" \
  --download-dir "$DATA_DIR/downloads/$CANDIDATE_ID" \
  --samples-dir "$DATA_DIR/samples/$CANDIDATE_ID/$SERIES_ID" \
  --index "$DATA_DIR/index/$CANDIDATE_ID/samples.jsonl" \
  --stats "$DATA_DIR/filtered/$CANDIDATE_ID/build_summary.json" \
  --data-root "$DATA_DIR"

echo "[$(date -Is)] build done candidate=$CANDIDATE_ID"
