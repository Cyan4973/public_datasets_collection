#!/usr/bin/env bash
# Fetch only the 196 AWQ '.scales' tensors (F16, 101,957,632 bytes) of
# Qwen/Qwen2.5-7B-Instruct-AWQ at a pinned revision, by HTTP byte ranges into the two
# safetensors shards. qweight/qzeros (packed int32), biases and the unquantized F16
# embedding/norm/lm_head tensors (~5.47 GB) are never requested.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_qwen25_7b_instruct_awq_group_scales_f16"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REVISION="b25037543e9394b818fdfca67ab2a00ecc7dd641"
BASE="https://huggingface.co/Qwen/Qwen2.5-7B-Instruct-AWQ/resolve/$REVISION"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-awq-scales-download/1.0"
PY="python3 -I $RECIPE_DIR/scripts/awq_scales.py"

mkdir -p "$DOWNLOAD_DIR/headers" "$DOWNLOAD_DIR/tensors" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$REVISION"

# cap_bytes <n>: --max-filesize value. curl applies --max-filesize to every hop of a
# --location chain, and the huggingface.co 302 to the Xet CDN carries a small body, so
# tiny caps would abort on the redirect itself. Floor at 1 MiB: still far below either
# shard (>= 1.5 GB), so a server that ignores Range and answers 200 is refused.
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

# 1. Small pinned metadata and license evidence.
fetch_small "$BASE/model.safetensors.index.json" "$DOWNLOAD_DIR/model.safetensors.index.json" 62662 \
  "559b6859f37625080bf49eea80806ecc2f859a13b316b7fae2ff4432b6308e36"
fetch_small "$BASE/LICENSE" "$DOWNLOAD_DIR/LICENSE" 11343 \
  "832dd9e00a68dd83b3c3fb9f5588dad7dcf337a0db50f7d9483f310cd292e92e"
fetch_small "$BASE/README.md" "$DOWNLOAD_DIR/README.md" 6368 \
  "0d578d3f0fc880ccaea80fcbfd49161b7c9b98e20e235b0a03608b9958c622af"
fetch_small "$BASE/config.json" "$DOWNLOAD_DIR/config.json" 841 \
  "ec0c1f5f875ad8bc1f78c5140c22dbdde1b55478442ad358e7a4d9ecf947a327"
grep -q "Version 2.0, January 2004" "$DOWNLOAD_DIR/LICENSE" || { echo "LICENSE is not Apache-2.0" >&2; exit 1; }
grep -q "^license: apache-2.0" "$DOWNLOAD_DIR/README.md" || { echo "model card license is not apache-2.0" >&2; exit 1; }
grep -q '"quant_method": "awq"' "$DOWNLOAD_DIR/config.json" || { echo "config is not AWQ" >&2; exit 1; }
grep -q '"group_size": 128' "$DOWNLOAD_DIR/config.json" || { echo "config group_size is not 128" >&2; exit 1; }

# 2. Safetensors headers of both shards (8-byte LE length prefix, then JSON).
while read -r shard hlen; do
  fetch_range "$BASE/$shard" 0 7 "$DOWNLOAD_DIR/headers/$shard.len"
  got=$(python3 -I -c 'import struct,sys;print(struct.unpack("<Q",open(sys.argv[1],"rb").read(8))[0])' \
    "$DOWNLOAD_DIR/headers/$shard.len")
  if [[ "$got" != "$hlen" ]]; then echo "$shard header length $got != pinned $hlen" >&2; exit 1; fi
  fetch_range "$BASE/$shard" 8 "$((8 + hlen - 1))" "$DOWNLOAD_DIR/headers/$shard.header.json"
done <<'EOF'
model-00001-of-00002.safetensors 70456
model-00002-of-00002.safetensors 11896
EOF

# 3. Plan (validates index + header hashes, dtype F16, shapes, companions, offsets),
#    then fetch each '.scales' tensor and check it semantically.
$PY plan --download-dir "$DOWNLOAD_DIR" > "$DOWNLOAD_DIR/plan.tsv"
n=0
total=0
while IFS=$'\t' read -r name shard start end len; do
  case "$name" in *.scales) ;; *) echo "refusing non-scales tensor $name" >&2; exit 1 ;; esac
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
echo "scales tensors present=$n bytes=$total"

# 4. Whole-set validation; records per-tensor sha256 in downloaded_tensors.tsv.
$PY validate --download-dir "$DOWNLOAD_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID bytes_on_disk=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
