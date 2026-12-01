#!/usr/bin/env bash
# Build uint8 VGGish embedding samples from the local features.tar.gz prefix only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="google_audioset_vggish_embeddings_u8"
PREFIX_REL="downloads/$DATASET_ID/features.tar.gz.prefix_0_59999999"
PREFIX_BYTES=60000000
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

prefix="$DATA_ROOT/$PREFIX_REL"
[ -f "$prefix" ] || { echo "FATAL: missing $prefix; run download.sh first" >&2; exit 1; }
[ "$(stat -c %s "$prefix")" = "$PREFIX_BYTES" ] || { echo "FATAL: prefix size is not $PREFIX_BYTES" >&2; exit 1; }
[ -f "$prefix.sha256" ] || { echo "FATAL: missing $prefix.sha256 written by download.sh" >&2; exit 1; }
(cd "$(dirname "$prefix")" && sha256sum --check --status "$(basename "$prefix").sha256") \
  || { echo "FATAL: prefix SHA-256 differs from the value recorded at download" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/audioset_features.py" build \
  --repo-root "$REPO_ROOT" --data-dir "$DATA_DIR" --prefix "$PREFIX_REL"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
