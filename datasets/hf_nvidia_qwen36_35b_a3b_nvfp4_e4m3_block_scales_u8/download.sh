#!/usr/bin/env bash
# Fetch the FP8 E4M3 NVFP4 block-scale tensors of the routed-expert down_proj matrices
# (every 8th expert of all 40 layers: 1,280 x 64 KiB = 83,886,080 bytes) of
# nvidia/Qwen3.6-35B-A3B-NVFP4 at a pinned revision, by HTTP byte ranges into the three
# ~10 GB safetensors shards. Packed FP4 weights and all other tensors are never requested.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_nvidia_qwen36_35b_a3b_nvfp4_e4m3_block_scales_u8"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REVISION="1355db6a052410cfd62085d94b58866fd0f2c3c5"
BASE="https://huggingface.co/nvidia/Qwen3.6-35B-A3B-NVFP4/resolve/$REVISION"
QWEN_REVISION="345d467b117d1fd5eda9b879a5988de9ae5f47a7"
QWEN_BASE="https://huggingface.co/Qwen/Qwen3.6-35B-A3B/resolve/$QWEN_REVISION"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-nvfp4-scales-download/1.0"
PY="python3 -I $RECIPE_DIR/scripts/nvfp4_scales.py"

mkdir -p "$DOWNLOAD_DIR/headers" "$DOWNLOAD_DIR/tensors" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$REVISION"

# cap_bytes <n>: --max-filesize value. curl applies --max-filesize to every hop of a
# --location chain and the huggingface.co 302 to the Xet CDN carries a ~1.1 KB body, so
# tiny caps abort on the redirect itself. Floor the cap at 1 MiB: far below any shard
# (>= 3.4 GB), so a server that ignores Range and answers 200 with a whole shard is
# refused before writing it.
cap_bytes() {
  local n="$1" floor=1048576
  if (( n < floor )); then echo "$floor"; else echo "$n"; fi
}

# fetch_small <url> <dest> <bytes> <sha256>: whole file, pinned by size and hash, resumable.
fetch_small() {
  local url="$1" dest="$2" bytes="$3" sha="$4" attempt
  if [[ -f "$dest" ]] && [[ "$(stat -c %s "$dest")" == "$bytes" ]] \
    && [[ "$(sha256sum "$dest" | awk '{print $1}')" == "$sha" ]]; then
    return 0
  fi
  for attempt in 1 2 3; do
    if [[ -f "$dest.part" ]] && (( $(stat -c %s "$dest.part") > bytes )); then rm -f "$dest.part"; fi
    curl --fail --silent --show-error --location -C - --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --max-filesize "$(cap_bytes $((bytes + 1)))" \
      --user-agent "$UA" --output "$dest.part" "$url" || true
    if [[ -f "$dest.part" ]] && [[ "$(stat -c %s "$dest.part")" == "$bytes" ]] \
      && [[ "$(sha256sum "$dest.part" | awk '{print $1}')" == "$sha" ]]; then
      mv "$dest.part" "$dest"
      return 0
    fi
    echo "size/hash mismatch for $url (attempt $attempt)" >&2
    rm -f "$dest.part"
  done
  echo "pinned resource changed or unreachable: $url" >&2
  exit 1
}

# fetch_range <url> <abs_start> <abs_end> <dest>: inclusive byte range, resumable by
# appending to <dest>.part. Every response must be HTTP 206 and never longer than asked.
fetch_range() {
  local url="$1" start="$2" end="$3" dest="$4"
  local want=$((end - start + 1)) have code attempt chunk="$4.chunk"
  if [[ -f "$dest" ]] && [[ "$(stat -c %s "$dest")" == "$want" ]]; then
    return 0
  fi
  touch "$dest.part"
  for attempt in $(seq 1 30); do
    have=$(stat -c %s "$dest.part")
    if (( have > want )); then rm -f "$dest.part"; touch "$dest.part"; have=0; fi
    if (( have == want )); then mv "$dest.part" "$dest"; return 0; fi
    rm -f "$chunk"
    code=$(curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --max-filesize "$(cap_bytes $((want - have + 1)))" \
      --range "$((start + have))-$end" --user-agent "$UA" \
      --write-out '%{http_code}' --output "$chunk" "$url") || true
    if [[ "$code" == "206" ]] && [[ -f "$chunk" ]] && (( $(stat -c %s "$chunk") <= want - have )); then
      cat "$chunk" >> "$dest.part"
    elif [[ "$code" == "206" ]] && [[ -f "$chunk" ]]; then
      echo "206 body larger than requested range for $url (attempt $attempt); discarding" >&2
      sleep 5
    elif [[ -f "$chunk" ]] && [[ "$code" != "206" ]]; then
      echo "unexpected HTTP status '$code' for range $((start + have))-$end of $url (attempt $attempt)" >&2
      sleep 5
    else
      echo "range request failed (status '$code') for $url (attempt $attempt), retrying" >&2
      sleep 5
    fi
    rm -f "$chunk"
  done
  echo "could not complete range $start-$end of $url" >&2
  exit 1
}

# 1. Small pinned metadata and license evidence.
fetch_small "$BASE/README.md" "$DOWNLOAD_DIR/README.md" 9936 \
  "1ee59fc444f6935222966d9336d1b37c7a1f3bb237ad4a09793ecaa9b462e2ad"
fetch_small "$BASE/config.json" "$DOWNLOAD_DIR/config.json" 58110 \
  "58aefa1c9eff7989f431d748f2ddec39446cb1fd2a69acc46e285c6a37b0cecc"
fetch_small "$BASE/hf_quant_config.json" "$DOWNLOAD_DIR/hf_quant_config.json" 35085 \
  "75fe7cc8d5836b58734e05ee67423a4ce91d602aaad45c8173a1b7597cd57663"
fetch_small "$QWEN_BASE/LICENSE" "$DOWNLOAD_DIR/QWEN_BASE_LICENSE" 11343 \
  "50cbab8a892c5f2993b8c7351a99182507472def3b1374558308605d99b86b32"
fetch_small "$BASE/model.safetensors.index.json" "$DOWNLOAD_DIR/model.safetensors.index.json" 13726227 \
  "d67403a4e9793c0ba8a136baf14b3b76ec7b32c822267978084895e07ebd8a3e"
grep -q "^license: apache-2.0" "$DOWNLOAD_DIR/README.md" || { echo "model card license is not apache-2.0" >&2; exit 1; }
grep -q "Version 2.0, January 2004" "$DOWNLOAD_DIR/QWEN_BASE_LICENSE" || { echo "base LICENSE is not Apache-2.0" >&2; exit 1; }
python3 -I - "$DOWNLOAD_DIR/hf_quant_config.json" <<'PYEOF' || { echo "hf_quant_config is not NVFP4 group_size 16 for every expert layer" >&2; exit 1; }
import json, sys
q = json.load(open(sys.argv[1]))["quantization"]["quantized_layers"]
for l in range(40):
    v = q[f"model.language_model.layers.{l}.mlp.experts"]
    assert v == {"quant_algo": "W4A16_NVFP4", "group_size": 16}, (l, v)
PYEOF

# 2. Safetensors headers of all three shards (8-byte LE length prefix, then JSON).
while read -r shard hlen; do
  fetch_range "$BASE/$shard" 0 7 "$DOWNLOAD_DIR/headers/$shard.len"
  got=$(python3 -I -c 'import struct,sys;print(struct.unpack("<Q",open(sys.argv[1],"rb").read(8))[0])' \
    "$DOWNLOAD_DIR/headers/$shard.len")
  if [[ "$got" != "$hlen" ]]; then echo "$shard header length $got != pinned $hlen" >&2; exit 1; fi
  fetch_range "$BASE/$shard" 8 "$((8 + hlen - 1))" "$DOWNLOAD_DIR/headers/$shard.header.json"
done <<'EOF'
model-00001-of-00003.safetensors 6937600
model-00002-of-00003.safetensors 8566488
model-00003-of-00003.safetensors 1253352
EOF

# 3. Plan (validates index + header hashes, contiguity, shard sizes, population,
#    dtype F8_E4M3 / shape [2048,32], companions) then fetch each 64 KiB tensor range.
$PY plan --download-dir "$DOWNLOAD_DIR" > "$DOWNLOAD_DIR/plan.tsv"
n=0
total=0
while IFS=$'\t' read -r name shard start end len; do
  case "$name" in *.down_proj.weight_scale) ;; *) echo "refusing tensor $name" >&2; exit 1 ;; esac
  fetch_range "$BASE/$shard" "$start" "$end" "$DOWNLOAD_DIR/tensors/$name.e4m3"
  n=$((n + 1))
  total=$((total + len))
  if (( n % 64 == 0 )); then echo "[$(date -Is)] fetched $n tensors ($total bytes)"; fi
done < "$DOWNLOAD_DIR/plan.tsv"
echo "scale tensors present=$n bytes=$total"

# 4. Whole-set semantic validation (sign bit, NaN, max code, distinct codes, modal share,
#    pinned per-tensor sha256 when the table exists); bad tensors are deleted, run fails.
$PY validate --download-dir "$DOWNLOAD_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID bytes_on_disk=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
