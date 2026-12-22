#!/usr/bin/env bash
# Independent re-derivation: re-decode every source.spm with a separate generic
# protobuf walker, compare byte-for-byte with each sample, re-check provenance,
# model-card license, index fields, min/max from stored f32, degeneracy, floors,
# and manifest sample_count / total_size_bytes.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_helsinki_opus_mt_spm_unigram_piece_score_f32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/opus_spm.py" verify \
  --repo-root "$REPO_ROOT" --data-dir "$DATA_ROOT" \
  --pinned "$RECIPE_DIR/pinned_repos.tsv" --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
