#!/usr/bin/env bash
# Stream the local data-0000.tar.gz and emit the first 1,000 kept
# <segment>.token.npy tensors as raw little-endian int16 samples.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="commaai_commavq_driving_video_vq_tokens_i16"
SHARD_SHA256="dde70cd3bd6905047e1e4d3e7e6e4fd281eb5d79912f951523e1d217215e84d8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

shard="$DATA_ROOT/downloads/$DATASET_ID/data-0000.tar.gz"
[ -f "$shard" ] || { echo "FATAL: missing $shard; run download.sh first" >&2; exit 1; }
printf '%s  %s\n' "$SHARD_SHA256" "$shard" | sha256sum --check --status \
  || { echo "FATAL: shard SHA-256 mismatch" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/commavq.py" build \
  --archive "$shard" \
  --data-root "$DATA_ROOT" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
