#!/usr/bin/env bash
# Fetch 72 MoE expert down_proj FP4 slices (experts 0 and 64 of each of the 36 layers,
# 4,147,200 packed bytes each, 298,598,400 bytes total) of openai/gpt-oss-120b at a pinned
# revision, by HTTP byte ranges into the 15 safetensors shards. Nothing else of the
# ~65 GB checkpoint is requested beyond the shard headers and small metadata files.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_gpt_oss_120b_mxfp4_e2m1_down_proj_codes_u8"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REVISION="b5c939de8f754692c1647ca79fbf85e8c1e70f8a"
BASE="https://huggingface.co/openai/gpt-oss-120b/resolve/$REVISION"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-gptoss120b-fp4-download/1.0"
PY="python3 -I $RECIPE_DIR/scripts/gptoss120b_fp4.py"

mkdir -p "$DOWNLOAD_DIR/headers" "$DOWNLOAD_DIR/slices" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$REVISION"

# cap_bytes <n>: --max-filesize value. curl applies --max-filesize to every hop of a
# --location chain, and the huggingface.co 302 to the Xet CDN carries a ~1.1 KB body, so
# tiny caps abort on the redirect itself. Floor at 1 MiB: still far below any shard
# (>= 4 GB), so a server that ignores Range and answers 200 is refused before writing.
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
# appending to <dest>.part. Each request must return HTTP 206.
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
fetch_small "$BASE/model.safetensors.index.json" "$DOWNLOAD_DIR/model.safetensors.index.json" 54511 \
  "ede2655fdc05008561983b6e0829c600727c28d591e071077377059f03a6c00e"
fetch_small "$BASE/LICENSE" "$DOWNLOAD_DIR/LICENSE" 11357 \
  "58d1e17ffe5109a7ae296caafcadfdbe6a7d176f0bc4ab01e12a689b0499d8bd"
fetch_small "$BASE/README.md" "$DOWNLOAD_DIR/README.md" 7111 \
  "92b0408cf5dce04e4c5e4e5f2be0361da710d3650baefd7d7519badd1c687919"
fetch_small "$BASE/USAGE_POLICY" "$DOWNLOAD_DIR/USAGE_POLICY" 201 \
  "fc48d386a7a7ff8b066f743cfe62df683ab16892450f5bb7357bb4de261cd037"
fetch_small "$BASE/config.json" "$DOWNLOAD_DIR/config.json" 2089 \
  "933aeb666a3fd851133ddd7686414f369bc564c4185fb5704416550879f10566"
grep -q "Version 2.0, January 2004" "$DOWNLOAD_DIR/LICENSE" || { echo "LICENSE is not Apache-2.0" >&2; exit 1; }
grep -q "^license: apache-2.0" "$DOWNLOAD_DIR/README.md" || { echo "model card license is not apache-2.0" >&2; exit 1; }
grep -q '"quant_method": "mxfp4"' "$DOWNLOAD_DIR/config.json" || { echo "config is not MXFP4" >&2; exit 1; }

# 2. Safetensors headers of all 15 shards (8-byte LE length prefix, then JSON).
while read -r shard hlen; do
  fetch_range "$BASE/$shard" 0 7 "$DOWNLOAD_DIR/headers/$shard.len"
  got=$(python3 -I -c 'import struct,sys;print(struct.unpack("<Q",open(sys.argv[1],"rb").read(8))[0])' \
    "$DOWNLOAD_DIR/headers/$shard.len")
  if [[ "$got" != "$hlen" ]]; then echo "$shard header length $got != pinned $hlen" >&2; exit 1; fi
  fetch_range "$BASE/$shard" 8 "$((8 + hlen - 1))" "$DOWNLOAD_DIR/headers/$shard.header.json"
done <<'EOF'
model-00000-of-00014.safetensors 4640
model-00001-of-00014.safetensors 6056
model-00002-of-00014.safetensors 4632
model-00003-of-00014.safetensors 6072
model-00004-of-00014.safetensors 4640
model-00005-of-00014.safetensors 6016
model-00006-of-00014.safetensors 4600
model-00007-of-00014.safetensors 4640
model-00008-of-00014.safetensors 4640
model-00009-of-00014.safetensors 7480
model-00010-of-00014.safetensors 4640
model-00011-of-00014.safetensors 6072
model-00012-of-00014.safetensors 2496
model-00013-of-00014.safetensors 4640
model-00014-of-00014.safetensors 6056
EOF

# 3. Plan (validates index + header hashes, dtype U8, shape [128,2880,90,16], contiguity
#    against pinned shard sizes) and fetch exactly one 4,147,200-byte expert slice each.
$PY plan --download-dir "$DOWNLOAD_DIR" > "$DOWNLOAD_DIR/plan.tsv"
n=0
total=0
while IFS=$'\t' read -r key shard start end len; do
  if [[ "$len" != "4147200" ]]; then echo "refusing slice $key of length $len" >&2; exit 1; fi
  dest="$DOWNLOAD_DIR/slices/$key.u8"
  fetch_range "$BASE/$shard" "$start" "$end" "$dest"
  if ! $PY check --key "$key" --file "$dest"; then
    echo "semantic check failed for $key; removing it" >&2
    rm -f "$dest"
    exit 1
  fi
  n=$((n + 1))
  total=$((total + len))
done < "$DOWNLOAD_DIR/plan.tsv"
echo "expert slices present=$n bytes=$total"

# 4. Whole-set validation; records per-slice sha256 in downloaded_slices.tsv.
$PY validate --download-dir "$DOWNLOAD_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID bytes_on_disk=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
