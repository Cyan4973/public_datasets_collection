#!/usr/bin/env bash
# Fetch only the self_attn.o_proj GPTQ tensors (qweight I32 [640,5120], plus the small
# qzeros and g_idx companions used for validation) of layers 0,2,...,46 of
# Qwen/Qwen2.5-14B-Instruct-GPTQ-Int4 at a pinned revision, by HTTP byte ranges into the
# three safetensors shards (317,521,920 tensor bytes). The rest of the ~10 GB checkpoint
# is never requested.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_qwen25_14b_instruct_gptq_int4_o_proj_codes_u8"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REVISION="08fdbde5eea15cd2aae884125fbfd604dec19818"
BASE="https://huggingface.co/Qwen/Qwen2.5-14B-Instruct-GPTQ-Int4/resolve/$REVISION"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-gptq-codes-download/1.0"
PY="python3 -I $RECIPE_DIR/scripts/gptq_codes.py"

mkdir -p "$DOWNLOAD_DIR/headers" "$DOWNLOAD_DIR/tensors" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$REVISION"

# Self-test the header parser and both unpackers before touching the network.
$PY selftest --out "$DOWNLOAD_DIR/selftest.safetensors" && rm -f "$DOWNLOAD_DIR/selftest.safetensors"

# cap_bytes <n>: --max-filesize value. curl applies --max-filesize to every hop of a
# --location chain, and the huggingface.co 302 to the CDN carries a small body, so tiny
# caps would abort on the redirect itself. Floor at 1 MiB: still far below any shard
# (>= 2 GB), so a server that ignores Range and answers 200 with the whole shard is refused.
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
    sleep 10
  done
  echo "pinned resource changed or unreachable: $url" >&2
  exit 1
}

# fetch_range <url> <abs_start> <abs_end> <dest>: inclusive byte range as one large
# request, resumable by appending to <dest>.part. Each response must be HTTP 206. Always
# request the huggingface.co resolve URL with -L; the signed CDN target is never cached.
# No --max-time: stalls are caught by --speed-limit/--speed-time. HTTP 429 is retried
# with backoff.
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
    code=$(curl --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --max-filesize "$(cap_bytes $((want - have + 1)))" \
      --range "$((start + have))-$end" --user-agent "$UA" \
      --write-out '%{http_code}' --output "$chunk" "$url") || true
    if [[ "$code" == "206" ]] && [[ -f "$chunk" ]] && (( $(stat -c %s "$chunk") <= want - have )); then
      cat "$chunk" >> "$dest.part"
    elif [[ "$code" == "206" ]] && [[ -f "$chunk" ]]; then
      echo "206 body larger than requested range for $url (attempt $attempt); discarding" >&2
      sleep 5
    elif [[ "$code" == "429" ]]; then
      echo "HTTP 429 rate limit for $url (attempt $attempt); backing off" >&2
      sleep $((30 * attempt < 300 ? 30 * attempt : 300))
    else
      echo "unexpected HTTP status '${code:-none}' for range $((start + have))-$end of $url (attempt $attempt)" >&2
      sleep 10
    fi
    rm -f "$chunk"
  done
  echo "could not complete range $start-$end of $url" >&2
  exit 1
}

# 1. Small pinned metadata and license evidence.
fetch_small "$BASE/model.safetensors.index.json" "$DOWNLOAD_DIR/model.safetensors.index.json" 129341 \
  "a757f0c0d926c58582ff046ea5738a188c7864afed48146ffa0dbcd955ef3405"
fetch_small "$BASE/LICENSE" "$DOWNLOAD_DIR/LICENSE" 11343 \
  "832dd9e00a68dd83b3c3fb9f5588dad7dcf337a0db50f7d9483f310cd292e92e"
fetch_small "$BASE/README.md" "$DOWNLOAD_DIR/README.md" 6394 \
  "fccc94093b4deb01798937fc5ef3bde65304611c467f60865b37c7012abf0bc4"
fetch_small "$BASE/config.json" "$DOWNLOAD_DIR/config.json" 1262 \
  "cb68030a01344bd9666c582dffa37c5c308b286539a5babcbfc0eea81a0f63ab"
grep -q "Version 2.0, January 2004" "$DOWNLOAD_DIR/LICENSE" || { echo "LICENSE is not Apache-2.0" >&2; exit 1; }
grep -q "^license: apache-2.0" "$DOWNLOAD_DIR/README.md" || { echo "model card license is not apache-2.0" >&2; exit 1; }
# quantization_config must be GPTQ bits=4, group_size=128, sym=true, desc_act=false
# (checked structurally by the plan step as well).
python3 -I -c '
import json, sys
q = json.load(open(sys.argv[1]))["quantization_config"]
want = {"quant_method": "gptq", "bits": 4, "group_size": 128, "sym": True, "desc_act": False}
bad = {k: q.get(k) for k, v in want.items() if q.get(k) != v}
sys.exit(f"unexpected quantization_config {bad}" if bad else 0)
' "$DOWNLOAD_DIR/config.json"

# 2. Safetensors headers of all three shards (8-byte LE length prefix, then JSON).
while read -r shard hlen; do
  fetch_range "$BASE/$shard" 0 7 "$DOWNLOAD_DIR/headers/$shard.len"
  got=$(python3 -I -c 'import struct,sys;print(struct.unpack("<Q",open(sys.argv[1],"rb").read(8))[0])' \
    "$DOWNLOAD_DIR/headers/$shard.len")
  if [[ "$got" != "$hlen" ]]; then echo "$shard header length $got != pinned $hlen" >&2; exit 1; fi
  fetch_range "$BASE/$shard" 8 "$((8 + hlen - 1))" "$DOWNLOAD_DIR/headers/$shard.header.json"
done <<'EOF'
model-00001-of-00003.safetensors 63392
model-00002-of-00003.safetensors 102808
model-00003-of-00003.safetensors 11904
EOF

# 3. Plan (validates index + header hashes, config, dtype I32 and shapes, and derives
#    byte offsets from each shard's own header), then fetch and check each tensor.
$PY plan --download-dir "$DOWNLOAD_DIR" > "$DOWNLOAD_DIR/plan.tsv"
n=0
total=0
while IFS=$'\t' read -r name shard start end len; do
  case "$name" in
    model.layers.*.self_attn.o_proj.qweight|model.layers.*.self_attn.o_proj.qzeros|model.layers.*.self_attn.o_proj.g_idx) ;;
    *) echo "refusing unexpected tensor $name" >&2; exit 1 ;;
  esac
  dest="$DOWNLOAD_DIR/tensors/$name.bin"
  fetch_range "$BASE/$shard" "$start" "$end" "$dest"
  if ! $PY check --download-dir "$DOWNLOAD_DIR" --name "$name" --file "$dest"; then
    echo "semantic check failed for $name; removing it" >&2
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
