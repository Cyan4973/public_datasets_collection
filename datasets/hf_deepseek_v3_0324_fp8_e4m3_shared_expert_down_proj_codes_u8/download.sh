#!/usr/bin/env bash
# Fetch the 58 MoE shared-expert down_proj FP8 E4M3 weight tensors (layers 3..60, each
# [7168, 2048] = 14,680,064 bytes, 851,443,712 bytes total) of deepseek-ai/DeepSeek-V3-0324
# at a pinned revision, by HTTP byte ranges into 58 of the 163 safetensors shards. Only the
# shard headers and four small metadata files are requested besides the tensors themselves
# (the full checkpoint is ~689 GB).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_deepseek_v3_0324_fp8_e4m3_shared_expert_down_proj_codes_u8"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REVISION="e9b33add76883f293d6bf61f6bd89b497e80e335"
BASE="https://huggingface.co/deepseek-ai/DeepSeek-V3-0324/resolve/$REVISION"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-dsv3-fp8-download/1.0"
PY="python3 -I $RECIPE_DIR/scripts/dsv3_fp8.py"
TENSOR_BYTES=14680064

mkdir -p "$DOWNLOAD_DIR/headers" "$DOWNLOAD_DIR/tensors" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$REVISION"

# cap_bytes <n>: --max-filesize value. curl applies --max-filesize to every hop of a
# --location chain, and the huggingface.co 302 to the Xet CDN carries a small body, so tiny
# caps would abort on the redirect itself. Floor at 1 MiB: far below any shard (>= 4.3 GB),
# so a server that ignores Range and answers 200 with the whole shard is refused early.
cap_bytes() {
  local n="$1" floor=1048576
  if (( n < floor )); then echo "$floor"; else echo "$n"; fi
}

# fetch_small <url> <dest> <bytes> <sha256>: whole small file, pinned by size and hash.
fetch_small() {
  local url="$1" dest="$2" bytes="$3" sha="$4" attempt
  if [[ -f "$dest" ]] && [[ "$(stat -c %s "$dest")" == "$bytes" ]] \
    && [[ "$(sha256sum "$dest" | awk '{print $1}')" == "$sha" ]]; then
    return 0
  fi
  for attempt in 1 2 3; do
    rm -f "$dest.part"
    curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --max-filesize "$(cap_bytes $((bytes + 1)))" \
      --user-agent "$UA" --output "$dest.part" "$url" || true
    if [[ -f "$dest.part" ]] && [[ "$(stat -c %s "$dest.part")" == "$bytes" ]] \
      && [[ "$(sha256sum "$dest.part" | awk '{print $1}')" == "$sha" ]]; then
      mv "$dest.part" "$dest"
      return 0
    fi
    echo "size/hash mismatch for $url (attempt $attempt)" >&2
  done
  echo "pinned resource changed or unreachable: $url" >&2
  exit 1
}

# fetch_range <url> <abs_start> <abs_end> <dest>: inclusive byte range, resumable by
# appending to <dest>.part. Every response must be HTTP 206 and no longer than requested.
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
      echo "range request failed for $url (attempt $attempt), retrying" >&2
      sleep 5
    fi
    rm -f "$chunk"
  done
  echo "could not complete range $start-$end of $url" >&2
  exit 1
}

# 1. Small pinned metadata and license evidence.
fetch_small "$BASE/model.safetensors.index.json" "$DOWNLOAD_DIR/model.safetensors.index.json" 8898324 \
  "a2c5d238ab1e8301a117336e9797e0d3551cb8f6dc9dc787318b23d8f54c9248"
fetch_small "$BASE/LICENSE" "$DOWNLOAD_DIR/LICENSE" 1064 \
  "1c8f573e830ca9b3ebfeb7ace1823146e22b66f99ee223840e7637c9e745e1c7"
fetch_small "$BASE/README.md" "$DOWNLOAD_DIR/README.md" 10655 \
  "598c401e426453f87161fb90a7c28a62e395b023a683c43d0793bf0d45753ba9"
fetch_small "$BASE/config.json" "$DOWNLOAD_DIR/config.json" 1660 \
  "79ddea672a62e95d3f0be27be434375538e1988975971cffcf87c96c1de84a65"
grep -q "^MIT License" "$DOWNLOAD_DIR/LICENSE" || { echo "LICENSE is not MIT" >&2; exit 1; }
grep -q "^license: mit" "$DOWNLOAD_DIR/README.md" || { echo "model card license is not mit" >&2; exit 1; }
grep -q "model weights are licensed under the \[MIT License\]" "$DOWNLOAD_DIR/README.md" \
  || { echo "model card lacks the weights license statement" >&2; exit 1; }
grep -q '"fmt": "e4m3"' "$DOWNLOAD_DIR/config.json" || { echo "config is not FP8 E4M3" >&2; exit 1; }

# 2. Safetensors headers of the 58 shards holding the selected tensors
#    (8-byte little-endian length prefix N, then N bytes of JSON). Lengths are pinned.
$PY shards > "$DOWNLOAD_DIR/shards.tsv"
while IFS=$'\t' read -r shard hlen; do
  fetch_range "$BASE/$shard" 0 7 "$DOWNLOAD_DIR/headers/$shard.len"
  got=$(python3 -I -c 'import struct,sys;print(struct.unpack("<Q",open(sys.argv[1],"rb").read(8))[0])' \
    "$DOWNLOAD_DIR/headers/$shard.len")
  if [[ "$got" != "$hlen" ]]; then echo "$shard header length $got != pinned $hlen" >&2; exit 1; fi
  fetch_range "$BASE/$shard" 8 "$((8 + hlen - 1))" "$DOWNLOAD_DIR/headers/$shard.header.json"
done < "$DOWNLOAD_DIR/shards.tsv"

# 3. Plan (index/header agreement, pinned header hashes, dtype F8_E4M3, shape [7168,2048],
#    pinned data_offsets, contiguity against pinned shard sizes, config MoE layer range)
#    and fetch exactly data_offsets + 8 + N of each tensor.
$PY plan --download-dir "$DOWNLOAD_DIR" > "$DOWNLOAD_DIR/plan.tsv"
n=0
total=0
while IFS=$'\t' read -r key shard start end len; do
  if [[ "$len" != "$TENSOR_BYTES" ]]; then echo "refusing tensor $key of length $len" >&2; exit 1; fi
  dest="$DOWNLOAD_DIR/tensors/$key.f8e4m3"
  fetch_range "$BASE/$shard" "$start" "$end" "$dest"
  if ! $PY check --key "$key" --file "$dest"; then
    echo "semantic check failed for $key; removing it" >&2
    rm -f "$dest"
    exit 1
  fi
  n=$((n + 1))
  total=$((total + len))
done < "$DOWNLOAD_DIR/plan.tsv"
echo "tensors present=$n bytes=$total"

# 4. Whole-set validation; records per-tensor sha256 in downloaded_tensors.tsv.
$PY validate --download-dir "$DOWNLOAD_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID bytes_on_disk=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
