#!/usr/bin/env bash
# Fetch only the GGUF header and the 28 blk.N.attn_q.weight Q3_K tensors
# (28 x 5,519,360 B = 154,542,080 B) of Qwen/Qwen2.5-7B-Instruct-GGUF
# qwen2.5-7b-instruct-q3_k_m.gguf (3,808,391,072 B) at a pinned revision, by HTTP
# byte ranges. The rest of the file is never requested.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_qwen25_7b_instruct_gguf_q3k_attn_q_codes_i8"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REVISION="bb5d59e06d9551d752d08b292a50eb208b07ab1f"
BASE="https://huggingface.co/Qwen/Qwen2.5-7B-Instruct-GGUF/resolve/$REVISION"
GGUF_URL="$BASE/qwen2.5-7b-instruct-q3_k_m.gguf"
FILE_SIZE=3808391072
FILE_ETAG="a96b16179dc6cc9afdf0cf7a96a80c199cbd00b9be207c3465be21cb721cca5e"
HEADER_BYTES=5953440
HEADER_SHA256="5ad5ff1e1f877dd18ae63f74286b8ffaa0a72f41ba2b28a579b74ddb008e2752"
TENSOR_BYTES=5519360
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-q3k-codes-download/1.0"
PY="python3 -I $RECIPE_DIR/scripts/q3k_codes.py"

mkdir -p "$DOWNLOAD_DIR/tensors" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$REVISION"

# Self-test the GGUF parser and the Q3_K unpackers before touching the network.
$PY selftest

# cap_bytes <n>: --max-filesize applies to every hop of the -L chain (the huggingface.co
# 302 carries a ~1 KB body), so floor it at 1 MiB. Still far below the 3.8 GB file, so a
# server that ignores Range and answers 200 with the whole file is refused.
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

# fetch_range <url> <abs_start> <abs_end> <dest>: inclusive byte range, resumable by
# appending further ranges to <dest>.part (never -C - combined with -r). Each response
# must be HTTP 206. Always the huggingface.co resolve URL with -L; the signed xet CDN
# target is never cached. No --max-time: stalls are caught by --speed-limit/--speed-time.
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

# 1. License evidence: model card and LICENSE, pinned by size and sha256.
fetch_small "$BASE/README.md" "$DOWNLOAD_DIR/README.md" 5633 \
  "b813de546b5f0a1d8c49307d428582fd649be627d9b33a60ecf807a3381af05e"
fetch_small "$BASE/LICENSE" "$DOWNLOAD_DIR/LICENSE" 11343 \
  "832dd9e00a68dd83b3c3fb9f5588dad7dcf337a0db50f7d9483f310cd292e92e"
grep -q "^license: apache-2.0" "$DOWNLOAD_DIR/README.md" || { echo "GGUF model card license is not apache-2.0" >&2; exit 1; }
grep -q "Apache License" "$DOWNLOAD_DIR/LICENSE" && grep -q "Version 2.0, January 2004" "$DOWNLOAD_DIR/LICENSE" \
  || { echo "LICENSE is not the Apache License 2.0 text" >&2; exit 1; }

# 2. The pinned file must still be the same LFS object (size and sha256 etag), checked by
#    a HEAD on the resolve URL (no -L: the headers of the 302 carry x-linked-*).
heads=""
for attempt in 1 2 3 4 5; do
  heads=$(curl --silent --show-error --head --retry 5 --retry-delay 5 --max-time 60 \
    --user-agent "$UA" "$GGUF_URL" | tr -d '\r') && [[ -n "$heads" ]] && break
  sleep 10
done
lsize=$(printf '%s\n' "$heads" | awk -F': ' 'tolower($1)=="x-linked-size"{print $2}' | tail -1)
letag=$(printf '%s\n' "$heads" | awk -F': ' 'tolower($1)=="x-linked-etag"{print $2}' | tail -1 | tr -d '"')
if [[ "$lsize" != "$FILE_SIZE" || "$letag" != "$FILE_ETAG" ]]; then
  echo "GGUF object changed: x-linked-size='$lsize' x-linked-etag='$letag'" >&2
  exit 1
fi
echo "HEAD ok: x-linked-size=$lsize x-linked-etag=$letag"

# 3. GGUF header (KV metadata + 339 tensor infos + alignment padding), pinned.
fetch_range "$GGUF_URL" 0 $((HEADER_BYTES - 1)) "$DOWNLOAD_DIR/header.bin"
if [[ "$(sha256sum "$DOWNLOAD_DIR/header.bin" | awk '{print $1}')" != "$HEADER_SHA256" ]]; then
  echo "header.bin sha256 differs from the pinned header; removing it" >&2
  rm -f "$DOWNLOAD_DIR/header.bin"
  exit 1
fi

# 4. Plan from the header itself (arch qwen2, file_type 12, every attn_q.weight type 11
#    with dims [3584,3584], contiguous aligned data section ending at the file size),
#    then fetch and check each tensor.
$PY plan --download-dir "$DOWNLOAD_DIR" > "$DOWNLOAD_DIR/plan.tsv"
n=0
total=0
while IFS=$'\t' read -r name layer start end len; do
  case "$name" in
    blk.*.attn_q.weight) ;;
    *) echo "refusing unexpected tensor $name" >&2; exit 1 ;;
  esac
  if [[ "$len" != "$TENSOR_BYTES" ]]; then
    echo "unexpected tensor span $len for $name" >&2; exit 1
  fi
  dest="$DOWNLOAD_DIR/tensors/$name.bin"
  fetch_range "$GGUF_URL" "$start" "$end" "$dest"
  if ! $PY check --download-dir "$DOWNLOAD_DIR" --name "$name" --file "$dest"; then
    echo "semantic check failed for $name; removing it" >&2
    rm -f "$dest"
    exit 1
  fi
  n=$((n + 1))
  total=$((total + len))
done < "$DOWNLOAD_DIR/plan.tsv"
echo "tensors present=$n bytes=$total"

# 5. Whole-set validation; records per-slice sha256 in downloaded_tensors.tsv.
$PY validate --download-dir "$DOWNLOAD_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID bytes_on_disk=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
