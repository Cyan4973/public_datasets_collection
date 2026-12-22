#!/usr/bin/env bash
# Fetch only the 32 model.layers.<L>.self_attn.v_proj.weight tensors (F16 [1024,4096],
# 268,435,456 bytes) of IntelLabs/sqft-mistral-7b-v0.3-60-base at a pinned revision,
# by HTTP byte ranges into the three ~4.5-5 GB safetensors shards. The shards are
# never fetched whole: only the 8-byte header length, the JSON header, and each
# v_proj span at 8 + header_len + data_offsets are requested.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_intellabs_sqft_mistral7b_v03_wanda60_v_proj_f16"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="IntelLabs/sqft-mistral-7b-v0.3-60-base"
REVISION="b2d0bf095f669ec5adcfdb4ca06a586bf570a289"
BASE="https://huggingface.co/$REPO/resolve/$REVISION"
API_URL="https://huggingface.co/api/models/$REPO/revision/$REVISION?blobs=true"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-sqft-vproj-download/1.0"
PY="python3 -I $RECIPE_DIR/scripts/sqft_vproj.py"

mkdir -p "$DOWNLOAD_DIR/headers" "$DOWNLOAD_DIR/tensors" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$REVISION"

# cap_bytes <n>: --max-filesize value. curl applies --max-filesize to every hop of a
# --location chain, and the huggingface.co 302 to the CDN carries a small body, so
# tiny caps would abort on the redirect itself. Floor at 1 MiB: still far below any
# shard (>= 4.5 GB), so a server that ignores Range and answers 200 is refused.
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
# appending to <dest>.part. Each request must return HTTP 206. Always request the
# huggingface.co resolve URL with -L; the signed CDN redirect target is never cached.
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

# 1. Hub API document for the pinned revision (dynamic counters, so asserted
#    semantically: sha, apache-2.0, not gated/private, shard LFS sha256/size).
API_JSON="$DOWNLOAD_DIR/hub_api_revision.json"
curl --fail --silent --show-error --location --retry 5 --retry-delay 2 --retry-all-errors \
  --max-time 120 --max-filesize 1000000 --user-agent "$UA" --output "$API_JSON.part" "$API_URL"
$PY check-api --file "$API_JSON.part"
mv "$API_JSON.part" "$API_JSON"

# 2. Small pinned metadata and license evidence.
fetch_small "$BASE/model.safetensors.index.json" "$DOWNLOAD_DIR/model.safetensors.index.json" 23950 \
  "e489ba553b87cde188d921b1a8283c2e0b9d33d635b88147d96ff0fcd6250016"
fetch_small "$BASE/README.md" "$DOWNLOAD_DIR/README.md" 1859 \
  "86f4c78d061724535c1af64a30de6981f7ab3820af0f0335e2458fadf8dd3596"
fetch_small "$BASE/config.json" "$DOWNLOAD_DIR/config.json" 662 \
  "431d52b6b8460dc2746c22b030c61a39f04c5d1965e6e9d46e5b11d662babfc8"
grep -q "^license: apache-2.0" "$DOWNLOAD_DIR/README.md" || { echo "model card license is not apache-2.0" >&2; exit 1; }
grep -q "Sparse Method: \[Wanda\]" "$DOWNLOAD_DIR/README.md" || { echo "model card is not the Wanda sparse model" >&2; exit 1; }
grep -q "Sparsity: 60%" "$DOWNLOAD_DIR/README.md" || { echo "model card sparsity is not 60%" >&2; exit 1; }
grep -q '"torch_dtype": "float16"' "$DOWNLOAD_DIR/config.json" || { echo "config torch_dtype is not float16" >&2; exit 1; }
grep -q '"num_hidden_layers": 32' "$DOWNLOAD_DIR/config.json" || { echo "config is not 32 layers" >&2; exit 1; }

# 3. Liveness: one-byte range GET on a shard must answer 206 after redirects.
probe=$(curl --silent --show-error --location --retry 5 --retry-delay 2 --retry-all-errors --max-time 60 \
  --range 0-0 --user-agent "$UA" --output /dev/null --write-out '%{http_code}' \
  "$BASE/model-00003-of-00003.safetensors") || true
[[ "$probe" == "206" ]] || { echo "shard URL does not honour Range requests (status '$probe')" >&2; exit 1; }

# 4. Safetensors headers of the three shards (8-byte LE length prefix, then JSON).
while read -r shard hlen; do
  fetch_range "$BASE/$shard" 0 7 "$DOWNLOAD_DIR/headers/$shard.len"
  got=$(python3 -I -c 'import struct,sys;print(struct.unpack("<Q",open(sys.argv[1],"rb").read(8))[0])' \
    "$DOWNLOAD_DIR/headers/$shard.len")
  if [[ "$got" != "$hlen" ]]; then echo "$shard header length $got != pinned $hlen" >&2; exit 1; fi
  fetch_range "$BASE/$shard" 8 "$((8 + hlen - 1))" "$DOWNLOAD_DIR/headers/$shard.header.json"
done <<'EOF'
model-00001-of-00003.safetensors 11128
model-00002-of-00003.safetensors 12248
model-00003-of-00003.safetensors 10136
EOF

# 5. Plan (validates index + header hashes, contiguous data sections, dtype F16,
#    shape [1024,4096], one v_proj per layer 0..31, shard taken from weight_map),
#    then fetch each v_proj span and check it semantically.
$PY plan --download-dir "$DOWNLOAD_DIR" > "$DOWNLOAD_DIR/plan.tsv"
n=0
total=0
while IFS=$'\t' read -r name shard start end len; do
  case "$name" in model.layers.*.self_attn.v_proj.weight) ;; *) echo "refusing non-v_proj tensor $name" >&2; exit 1 ;; esac
  dest="$DOWNLOAD_DIR/tensors/$name.f16"
  fetch_range "$BASE/$shard" "$start" "$end" "$dest"
  if ! $PY check --download-dir "$DOWNLOAD_DIR" --name "$name" --file "$dest"; then
    echo "semantic check failed for $name; removing it" >&2
    rm -f "$dest"
    exit 1
  fi
  n=$((n + 1))
  total=$((total + len))
done < "$DOWNLOAD_DIR/plan.tsv"
echo "v_proj tensors present=$n bytes=$total"

# 6. Whole-set validation; records per-tensor sha256 (must be distinct) in
#    downloaded_tensors.tsv.
$PY validate --download-dir "$DOWNLOAD_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID bytes_on_disk=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
