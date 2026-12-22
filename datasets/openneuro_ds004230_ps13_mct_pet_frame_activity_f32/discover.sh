#!/usr/bin/env bash
# Metadata-only preflight: reproduces selection.tsv from one anonymous S3
# ListObjectsV2 page of ds004230 (209 objects, not truncated). Downloads no
# image payloads. Compare the output with the pinned selection.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="openneuro_ds004230_ps13_mct_pet_frame_activity_f32"
OUT_DIR="${DISCOVERY_OUT_DIR:-$DATA_ROOT/discovery/$DATASET_ID}"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$OUT_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/discover.$RUN_TS.log" "$LOG_DIR/discover.latest.log") 2>&1
echo "[$(date -Is)] discovery start dataset=$DATASET_ID out=$OUT_DIR"

curl --fail --silent --show-error --location --max-time 120 \
  --output "$OUT_DIR/listing.xml" \
  "https://s3.amazonaws.com/openneuro.org?list-type=2&prefix=ds004230/"
python3 -I "$RECIPE_DIR/scripts/discover_selection.py" \
  --listing "$OUT_DIR/listing.xml" --out "$OUT_DIR/selection.tsv"

if cmp -s "$OUT_DIR/selection.tsv" "$RECIPE_DIR/selection.tsv"; then
  echo "discovered selection matches pinned selection.tsv"
else
  echo "WARNING: discovered selection differs from pinned selection.tsv" >&2
  diff "$RECIPE_DIR/selection.tsv" "$OUT_DIR/selection.tsv" | head -20 >&2 || true
fi
echo "[$(date -Is)] discovery done dataset=$DATASET_ID"
