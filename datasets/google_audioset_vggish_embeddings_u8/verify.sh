#!/usr/bin/env bash
# Independently re-derive every sample from the local prefix and check output.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="google_audioset_vggish_embeddings_u8"
PREFIX_REL="downloads/$DATASET_ID/features.tar.gz.prefix_0_59999999"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/verify_audioset.py" \
  --repo-root "$REPO_ROOT" --data-dir "$DATA_DIR" \
  --manifest "$RECIPE_DIR/manifest.toml" --prefix "$PREFIX_REL"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
