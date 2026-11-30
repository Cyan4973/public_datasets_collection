#!/usr/bin/env bash
# Fetch only the 48 MXFP4 *_scales tensors (U8, ~597 MB) of openai/gpt-oss-20b at a
# pinned revision, by HTTP byte ranges into the three safetensors shards. The *_blocks
# tensors (FP4 nibbles, ~12.6 GB) are never requested.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_gpt_oss_20b_mxfp4_e8m0_block_scales_u8"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REVISION="6cee5e81ee83917806bbde320786a8fb61efebee"
BASE="https://huggingface.co/openai/gpt-oss-20b/resolve/$REVISION"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-gptoss-scales-download/1.0"
PY="python3 -I $RECIPE_DIR/scripts/gptoss_scales.py"

mkdir -p "$DOWNLOAD_DIR/headers" "$DOWNLOAD_DIR/tensors" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$REVISION"

# cap_bytes <n>: --max-filesize value. curl 7.x applies --max-filesize to every hop of a
# --location chain, and the huggingface.co 302 to the Xet CDN carries a ~1.1 KB body
# (Content-Length 1112), so tiny caps (e.g. 9 bytes for the 8-byte header prefix) abort on
# the redirect itself. Floor the cap at 1 MiB: still far below any shard (>= 4 GB), so a
# server that ignores Range and answers 200 with the whole shard is refused before writing.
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
# appending to <dest>.part. Each request must return HTTP 206; a 200 (full shard, GBs)
# is refused by --max-filesize before any body is written.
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
fetch_small "$BASE/model.safetensors.index.json" "$DOWNLOAD_DIR/model.safetensors.index.json" 36355 \
  "0e085b977c4c9942f85938828e8c989ed7d5cdabf852e4da6a67c116cd502cd1"
fetch_small "$BASE/LICENSE" "$DOWNLOAD_DIR/LICENSE" 11357 \
  "58d1e17ffe5109a7ae296caafcadfdbe6a7d176f0bc4ab01e12a689b0499d8bd"
fetch_small "$BASE/README.md" "$DOWNLOAD_DIR/README.md" 7095 \
  "03c2fcf292549176757b85c911e7dcf527aef3e4241d64b6caec94af3ecf3ac2"
fetch_small "$BASE/config.json" "$DOWNLOAD_DIR/config.json" 1806 \
  "3a2a26ded679375b7928ddeca59764df7cea83220c1961035f6d6e232659e9ce"
grep -q "Version 2.0, January 2004" "$DOWNLOAD_DIR/LICENSE" || { echo "LICENSE is not Apache-2.0" >&2; exit 1; }
grep -q "^license: apache-2.0" "$DOWNLOAD_DIR/README.md" || { echo "model card license is not apache-2.0" >&2; exit 1; }
grep -q '"quant_method": "mxfp4"' "$DOWNLOAD_DIR/config.json" || { echo "config is not MXFP4" >&2; exit 1; }

# 2. Safetensors headers of all three shards (8-byte LE length prefix, then JSON).
while read -r shard hlen; do
  fetch_range "$BASE/$shard" 0 7 "$DOWNLOAD_DIR/headers/$shard.len"
  got=$(python3 -I -c 'import struct,sys;print(struct.unpack("<Q",open(sys.argv[1],"rb").read(8))[0])' \
    "$DOWNLOAD_DIR/headers/$shard.len")
  if [[ "$got" != "$hlen" ]]; then echo "$shard header length $got != pinned $hlen" >&2; exit 1; fi
  fetch_range "$BASE/$shard" 8 "$((8 + hlen - 1))" "$DOWNLOAD_DIR/headers/$shard.header.json"
done <<'EOF'
model-00000-of-00002.safetensors 22240
model-00001-of-00002.safetensors 22304
model-00002-of-00002.safetensors 7568
EOF

# 3. Plan (validates index + header hashes, dtype U8, shapes, offsets) and fetch scales.
$PY plan --download-dir "$DOWNLOAD_DIR" > "$DOWNLOAD_DIR/plan.tsv"
n=0
total=0
while IFS=$'\t' read -r name shard start end len; do
  case "$name" in *_scales) ;; *) echo "refusing non-scales tensor $name" >&2; exit 1 ;; esac
  dest="$DOWNLOAD_DIR/tensors/$name.u8"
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
