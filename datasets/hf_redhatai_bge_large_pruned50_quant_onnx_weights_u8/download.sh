#!/usr/bin/env bash
# Fetch the pinned DeepSparse ONNX export of RedHatAI/bge-large-en-v1.5-sparse
# (one 431,097,315-byte model.onnx, LFS sha256 pinned) plus the model card and
# config as license/architecture evidence. Resumable; no hard --max-time.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_redhatai_bge_large_pruned50_quant_onnx_weights_u8"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REVISION="2751ac97d5c272ea9b845a095c194dfd815df7a3"
BASE="https://huggingface.co/RedHatAI/bge-large-en-v1.5-sparse/resolve/$REVISION"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-bge-sparse-u8-download/1.0"

ONNX_SIZE=431097315
ONNX_SHA256="06ef7df1f83b2a9e0817ae9e9729abbe5e8b1d0cb6028aa49ab05141eb4abb25"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$REVISION"

# fetch <url> <dest> <bytes> <sha256>: resumable into <dest>.part, pinned by size and hash.
fetch() {
  local url="$1" dest="$2" bytes="$3" sha="$4" attempt have
  if [[ -f "$dest" ]] && [[ "$(stat -c %s "$dest")" == "$bytes" ]] \
    && [[ "$(sha256sum "$dest" | awk '{print $1}')" == "$sha" ]]; then
    echo "present: $dest"
    return 0
  fi
  rm -f "$dest"
  for attempt in 1 2 3 4 5; do
    if [[ -f "$dest.part" ]]; then
      have=$(stat -c %s "$dest.part")
      if (( have > bytes )); then rm -f "$dest.part"; fi
    fi
    if [[ -f "$dest.part" ]] && [[ "$(stat -c %s "$dest.part")" == "$bytes" ]]; then
      break
    fi
    curl --fail --silent --show-error --location -C - --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --max-filesize "$((bytes + 1048576))" \
      --user-agent "$UA" --output "$dest.part" "$url" || echo "curl attempt $attempt for $url failed; resuming" >&2
  done
  if [[ ! -f "$dest.part" ]] || [[ "$(stat -c %s "$dest.part")" != "$bytes" ]]; then
    echo "size mismatch for $url: got $(stat -c %s "$dest.part" 2>/dev/null || echo none), want $bytes" >&2
    exit 1
  fi
  if [[ "$(sha256sum "$dest.part" | awk '{print $1}')" != "$sha" ]]; then
    echo "sha256 mismatch for $url; discarding" >&2
    rm -f "$dest.part"
    exit 1
  fi
  mv "$dest.part" "$dest"
  echo "fetched: $dest ($bytes bytes)"
}

fetch "$BASE/README.md" "$DOWNLOAD_DIR/README.md" 11822 \
  "c283b128714e688219a6f4bcca1356ad66bfcf2dfb6207c10cd49f378157585c"
fetch "$BASE/config.json" "$DOWNLOAD_DIR/config.json" 742 \
  "a6219098f3b85062181d94fc87e517207fa490c39fa3e2550b72034b3849dbae"
grep -q "^license: mit$" "$DOWNLOAD_DIR/README.md" || { echo "model card license is not mit" >&2; exit 1; }
grep -q '"num_hidden_layers": 24' "$DOWNLOAD_DIR/config.json" || { echo "config is not a 24-layer model" >&2; exit 1; }
grep -q '"hidden_size": 1024' "$DOWNLOAD_DIR/config.json" || { echo "config hidden_size is not 1024" >&2; exit 1; }

fetch "$BASE/model.onnx" "$DOWNLOAD_DIR/model.onnx" "$ONNX_SIZE" "$ONNX_SHA256"

# Semantic validation: walk the protobuf, require exactly 144 2-D UINT8
# MatMul.weight_quantized initializers bound to MatMulInteger b_zero_point == 128.
if ! python3 -I "$RECIPE_DIR/scripts/bge_sparse_u8.py" check --onnx "$DOWNLOAD_DIR/model.onnx"; then
  echo "semantic check of model.onnx failed; keeping the file for inspection but failing" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID bytes_on_disk=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
