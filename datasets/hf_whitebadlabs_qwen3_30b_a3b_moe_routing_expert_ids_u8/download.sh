#!/usr/bin/env bash
# Fetch the pinned qwen3moe subset (npz + json) and the dataset card of
# whitebadlabs/moe-routing-traces at revision 7dd8d9cca234d89d4a39fe714855a04beff48477.
# Only qwen3moe/qwen3moe_v1.{npz,json} and README.md are fetched; the other subsets
# (gptoss, dsv2lite, qwen36, glm53flash_m1, dsv4pro_calib) are deliberately excluded.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ABS="$DATA_DIR" ;; *) DATA_ABS="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_whitebadlabs_qwen3_30b_a3b_moe_routing_expert_ids_u8"
REVISION="7dd8d9cca234d89d4a39fe714855a04beff48477"
BASE="https://huggingface.co/datasets/whitebadlabs/moe-routing-traces/resolve/$REVISION"
DOWNLOAD_DIR="$DATA_ABS/downloads/$DATASET_ID"
LOG_DIR="$DATA_ABS/logs/$DATASET_ID"
UA="openzl-public-datasets-moe-routing/1.0"

NPZ_BYTES=461409578
NPZ_SHA256="e9e4333e5b52539b10d6d49f8a944e219c3626c2b6c69660adfe29c789e7e48a"
JSON_BYTES=303295
JSON_SHA256="692b40752e429848f1182f0d4bd5abd23e68d94a2fb02c87ca4d931b241bfa11"
README_BYTES=5806
README_SHA256="e15fca5b6c4287cd6949b12169e169de82e5c5571555ab54d12610cf0f89d577"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$REVISION"

check_file() {
  local path="$1" bytes="$2" sha="$3"
  local actual
  actual="$(wc -c < "$path" | tr -d ' ')"
  if [ "$actual" != "$bytes" ]; then
    echo "FATAL: $path size $actual != $bytes" >&2
    return 1
  fi
  printf '%s  %s\n' "$sha" "$path" | sha256sum --check --status || {
    echo "FATAL: $path SHA-256 mismatch (expected $sha)" >&2
    return 1
  }
  echo "ok path=$(basename "$path") bytes=$bytes sha256=$sha"
}

fetch() {
  local url="$1" out="$2" bytes="$3" sha="$4"
  if [ -s "$out" ] && check_file "$out" "$bytes" "$sha"; then
    echo "cache_hit path=$out"
    return 0
  fi
  rm -f "$out"
  # A .part larger than expected cannot be resumed meaningfully.
  if [ -f "$out.part" ] && [ "$(wc -c < "$out.part" | tr -d ' ')" -gt "$bytes" ]; then
    rm -f "$out.part"
  fi
  echo "downloading url=$url expected_bytes=$bytes"
  curl --fail --location --continue-at - \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 \
    --user-agent "$UA" --output "$out.part" "$url"
  check_file "$out.part" "$bytes" "$sha" || { rm -f "$out.part"; exit 1; }
  mv "$out.part" "$out"
}

fetch "$BASE/README.md" "$DOWNLOAD_DIR/README.md" "$README_BYTES" "$README_SHA256"
fetch "$BASE/qwen3moe/qwen3moe_v1.json" "$DOWNLOAD_DIR/qwen3moe_v1.json" "$JSON_BYTES" "$JSON_SHA256"
fetch "$BASE/qwen3moe/qwen3moe_v1.npz" "$DOWNLOAD_DIR/qwen3moe_v1.npz" "$NPZ_BYTES" "$NPZ_SHA256"

# Semantic validation: license text, model metadata, ZIP central directory (all STORED,
# 2,387 ids_<r>_{prefill,decode}.npy members, row totals equal to the json routed_rows).
python3 -I "$RECIPE_DIR/scripts/moe_routing.py" validate \
  --npz "$DOWNLOAD_DIR/qwen3moe_v1.npz" \
  --json "$DOWNLOAD_DIR/qwen3moe_v1.json" \
  --readme "$DOWNLOAD_DIR/README.md"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
