#!/usr/bin/env bash
# Independently re-derive every sample: re-check each file's pieces against
# pieces.sha256, re-parse the HDF5 metadata, read the iprs chunk index a
# second way (raw v1 B-tree leaf parse of the layout message, compared with
# h5lite's recursive descent), inflate the chunks with a streamed
# decompressor and stitch them row-by-row (build pastes chunk-by-chunk),
# compare byte-for-byte with the sample, recompute code counts with a
# different counter under the same fill / no-value / degeneracy policy, and
# check index rows, family-level degeneracy and manifest totals.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="ncei_isccp_h_hxg_ir_cloud_top_pressure_codes_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

export PYTHONDONTWRITEBYTECODE=1
python3 -I "$RECIPE_DIR/scripts/isccp.py" verify \
  --sources "$RECIPE_DIR/sources.tsv" \
  --downloads "$DATA_ROOT/downloads/$DATASET_ID" \
  --data-root "$DATA_ROOT" \
  --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
