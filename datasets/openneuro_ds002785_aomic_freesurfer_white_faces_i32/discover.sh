#!/usr/bin/env bash
# Metadata-only preflight: reproduces selection.tsv from anonymous S3 listings
# and 128-byte header range GETs. It downloads no whole surface payloads.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="openneuro_ds002785_aomic_freesurfer_white_faces_i32"
OUT_DIR="$DATA_ROOT/discovery/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
TARGET="${TARGET_PARTICIPANTS:-60}"

mkdir -p "$OUT_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/discover.$RUN_TS.log" "$LOG_DIR/discover.latest.log") 2>&1
echo "[$(date -Is)] discovery start dataset=$DATASET_ID target=$TARGET"
python3 -I "$RECIPE_DIR/scripts/discover_selection.py" \
  --target "$TARGET" --out "$OUT_DIR/selection.tsv" --summary "$OUT_DIR/summary.json"
if cmp -s "$OUT_DIR/selection.tsv" "$RECIPE_DIR/selection.tsv"; then
  echo "discovered selection matches pinned selection.tsv"
else
  echo "WARNING: discovered selection differs from pinned selection.tsv" >&2
  diff "$RECIPE_DIR/selection.tsv" "$OUT_DIR/selection.tsv" | head -20 >&2 || true
fi
echo "[$(date -Is)] discovery done dataset=$DATASET_ID"
