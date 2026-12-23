#!/usr/bin/env bash
# Decode the four local train_v2.0 token shards and emit every full 17-frame
# Cosmos DV8x8x8 chunk (3x32x32 codes) as one little-endian uint16 sample.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_1x_worldmodel_cosmos_dv8x8x8_video_tokens_u16"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

SHARD_SHAS=(
  "0 c8be763868398ec848abc115e1dd3860ff83266390b4f622e13e7e719d6066e2"
  "33 218ff6972d217bf58e4caa3269606771ca122663d0c9e5f52d6f90996a33c657"
  "66 f2becdbceab8d5e6496e7896a89143bf974e33bbdeb77fca25199bf9742280d6"
  "99 c8a0dd6bc0d8b9f332c5bb26d3031cc4a2ff50cfd48fb8de29845197745d8f8a"
)
for spec in "${SHARD_SHAS[@]}"; do
  read -r k sha <<<"$spec"
  f="$DL/video_$k.bin"
  [ -f "$f" ] || { echo "FATAL: missing $f; run download.sh first" >&2; exit 1; }
  printf '%s  %s\n' "$sha" "$f" | sha256sum --check --status \
    || { echo "FATAL: video_$k.bin SHA-256 mismatch" >&2; exit 1; }
  [ -f "$DL/metadata_$k.json" ] || { echo "FATAL: missing metadata_$k.json" >&2; exit 1; }
done

python3 -I "$RECIPE_DIR/scripts/cosmos_tokens.py" selftest
python3 -I "$RECIPE_DIR/scripts/cosmos_tokens.py" build \
  --dl "$DL" \
  --data-root "$DATA_ROOT" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
