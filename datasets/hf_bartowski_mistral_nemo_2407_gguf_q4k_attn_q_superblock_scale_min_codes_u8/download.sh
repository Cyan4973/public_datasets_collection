#!/usr/bin/env bash
# Fetch only the GGUF header and the 40 blk.N.attn_q.weight Q4_K tensors
# (40 x 11,796,480 B = 471,859,200 B) of bartowski/Mistral-Nemo-Instruct-2407-GGUF
# Mistral-Nemo-Instruct-2407-Q4_K_M.gguf (7,477,208,192 B) at a pinned revision, by HTTP
# byte ranges, plus the two model cards used as license evidence. The rest of the file is
# never requested.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_bartowski_mistral_nemo_2407_gguf_q4k_attn_q_superblock_scale_min_codes_u8"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REVISION="a2dd64a0a76ea1bdb2bb6ab6fa5496b003c7c908"
BASE="https://huggingface.co/bartowski/Mistral-Nemo-Instruct-2407-GGUF/resolve/$REVISION"
BASE_MODEL_REVISION="04d8a90549d23fc6bd7f642064003592df51e9b3"
BASE_MODEL="https://huggingface.co/mistralai/Mistral-Nemo-Instruct-2407/resolve/$BASE_MODEL_REVISION"
GGUF_URL="$BASE/Mistral-Nemo-Instruct-2407-Q4_K_M.gguf"
FILE_SIZE=7477208192
FILE_ETAG="7c1a10d202d8788dbe5628dc962254d10654c853cae6aaeca0618f05490d4a46"
HEADER_BYTES=7885952
HEADER_SHA256="c324172840fb89213d1c5946c79de715ca2c65f343f6007400682a0187b6c693"
TENSOR_BYTES=11796480
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-q4k-scale-min-download/1.0"
PY="python3 -I $RECIPE_DIR/scripts/q4k_scale_min.py"

mkdir -p "$DOWNLOAD_DIR/tensors" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$REVISION"

# Self-test the GGUF parser and the Q4_K scale/min unpackers before touching the network.
$PY selftest

# cap_bytes <n>: --max-filesize applies to every hop of the -L chain (the huggingface.co
# 302 carries a small body), so floor it at 1 MiB. Still far below the 7.5 GB file, so a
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

# fetch_range <url> <abs_start> <abs_end> <dest>: one whole inclusive byte range
# (curl -fL -r start-end) into <dest>.part. -C - is never combined with -r: instead the
# response must be HTTP 206 and <dest>.part exactly end-start+1 bytes, otherwise the
# partial file is deleted and the WHOLE extent is fetched again (extents are at most
# 11.8 MB, so a whole re-fetch is cheap). A completed <dest> of the exact length is kept
# across re-runs. Always the huggingface.co resolve URL with -L; the signed xet CDN
# target is never cached. No --max-time: stalls are caught by --speed-limit/--speed-time.
fetch_range() {
  local url="$1" start="$2" end="$3" dest="$4"
  local want=$((end - start + 1)) got code attempt
  if [[ -f "$dest" ]] && [[ "$(stat -c %s "$dest")" == "$want" ]]; then
    return 0
  fi
  rm -f "$dest"
  for attempt in $(seq 1 20); do
    rm -f "$dest.part"
    code=$(curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --max-filesize "$(cap_bytes $((want + 1)))" \
      --range "$start-$end" --user-agent "$UA" \
      --write-out '%{http_code}' --output "$dest.part" "$url") || true
    got=$( [[ -f "$dest.part" ]] && stat -c %s "$dest.part" || echo 0 )
    if [[ "$code" == "206" ]] && (( got == want )); then
      mv "$dest.part" "$dest"
      return 0
    fi
    rm -f "$dest.part"
    if [[ "$code" == "429" ]]; then
      echo "HTTP 429 rate limit for $url (attempt $attempt); backing off" >&2
      sleep $((30 * attempt < 300 ? 30 * attempt : 300))
    else
      echo "range $start-$end of $url: HTTP '${code:-none}', $got of $want bytes (attempt $attempt); re-fetching whole extent" >&2
      sleep 10
    fi
  done
  echo "could not fetch range $start-$end of $url" >&2
  exit 1
}

# 1. License evidence: the pinned bartowski model card and the pinned upstream
#    mistralai/Mistral-Nemo-Instruct-2407 card, each by size and sha256.
fetch_small "$BASE/README.md" "$DOWNLOAD_DIR/README.md" 10843 \
  "987b63374b1441d14b35efa83705bd6732768f53f8e5b731f818d7181e1f5b2e"
fetch_small "$BASE_MODEL/README.md" "$DOWNLOAD_DIR/base_model_README.md" 10518 \
  "445377992e7404021555e689a5df79b90a3293c38829ec1dcaa9dfed5b7526b0"
grep -q "^license: apache-2.0" "$DOWNLOAD_DIR/README.md" || { echo "GGUF model card license is not apache-2.0" >&2; exit 1; }
grep -q "^base_model: mistralai/Mistral-Nemo-Instruct-2407" "$DOWNLOAD_DIR/README.md" \
  || { echo "GGUF model card base_model differs" >&2; exit 1; }
grep -q "^license: apache-2.0" "$DOWNLOAD_DIR/base_model_README.md" \
  && grep -q "Released under the \*\*Apache 2 License\*\*" "$DOWNLOAD_DIR/base_model_README.md" \
  || { echo "base model card license is not apache-2.0" >&2; exit 1; }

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

# 3. GGUF header (44 KV incl. tokenizer arrays + 363 tensor infos + alignment padding), pinned.
fetch_range "$GGUF_URL" 0 $((HEADER_BYTES - 1)) "$DOWNLOAD_DIR/header.bin"
if [[ "$(sha256sum "$DOWNLOAD_DIR/header.bin" | awk '{print $1}')" != "$HEADER_SHA256" ]]; then
  echo "header.bin sha256 differs from the pinned header; removing it" >&2
  rm -f "$DOWNLOAD_DIR/header.bin"
  exit 1
fi

# 4. Plan from the header itself (arch llama, file_type 15, general.license apache-2.0,
#    every attn_q.weight type 12 with dims [5120,4096], contiguous aligned data section
#    ending at the file size), then fetch and semantically check each tensor.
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
