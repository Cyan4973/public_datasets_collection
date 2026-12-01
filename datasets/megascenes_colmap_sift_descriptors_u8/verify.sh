#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="megascenes_colmap_sift_descriptors_u8"
LOG_DIR="$REPO_ROOT/$DATA_DIR/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

# Independent re-derivation: a second SQLite query path (IDs listed, sorted in
# Python, each blob fetched by primary key), sample hashes, index, stats and
# manifest counts must all match.
python3 -I "$RECIPE_DIR/scripts/megascenes_descriptors.py" verify \
  --repo-root "$REPO_ROOT" --data-dir "$DATA_DIR" \
  --sources "$RECIPE_DIR/sources.tsv" --expect-files 48 \
  --manifest "$RECIPE_DIR/manifest.toml"
rmdir "$REPO_ROOT/$DATA_DIR/tmp/$DATASET_ID" 2>/dev/null || true

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
