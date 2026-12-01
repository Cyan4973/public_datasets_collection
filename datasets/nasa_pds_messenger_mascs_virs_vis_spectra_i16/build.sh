#!/usr/bin/env bash
# Decode every pinned MASCS VIRS visible-channel EDR product (local files only)
# into one raw little-endian int16 sample: pixels 0..361 of every row, rows in
# file order.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
[[ "$DATA_DIR" = /* ]] || DATA_DIR="$REPO_ROOT/$DATA_DIR"
CANDIDATE_ID="nasa_pds_messenger_mascs_virs_vis_spectra_i16"
LOG_DIR="$DATA_DIR/logs/$CANDIDATE_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start candidate=$CANDIDATE_ID"

python3 -I "$RECIPE_DIR/scripts/virs.py" build \
  --sources "$RECIPE_DIR/sources.tsv" \
  --download-dir "$DATA_DIR/downloads/$CANDIDATE_ID" \
  --data-dir "$DATA_DIR"

echo "[$(date -Is)] build done candidate=$CANDIDATE_ID"
