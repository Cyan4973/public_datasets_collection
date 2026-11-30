#!/usr/bin/env bash
# Fetch only the packed U8 BitLinear weight tensors of layers 0,4,...,28 of the
# pinned microsoft/bitnet-b1.58-2B-4T checkpoint by HTTP byte ranges (never the
# whole 1.18 GB model.safetensors), plus pinned metadata, then validate them.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_bitnet_b158_2b4t_ternary_weights_i8"
REVISION="04c3b9ad9361b824064a1f25ea60a8be9599b127"
BASE_URL="https://huggingface.co/microsoft/bitnet-b1.58-2B-4T/resolve/$REVISION"
MODEL_URL="$BASE_URL/model.safetensors"
MODEL_BYTES=1178623988
HEADER_BYTES=61008  # u64 length (61000) + JSON header
HEADER_SHA256="d1b503b9c09187b74f230df73cb0b18a5567d0732e9bf1e4b65317f4af0d040a"
LICENSE_SHA256="646f8936b8ddcd14e13e578ff6857e368780b0d1a4f6066bee89211923a373e2"
CONFIG_SHA256="2b43e80788972e6d53967b01ac3609d7df23cf0aabb0c866e51be694a59c1149"
CARD_SHA256="d945337057d24807958449cadead36fb57bf38ab259f3dc8d75c07e2fe7188c2"
EXPECTED_PACKED_BYTES=138936320
UA="openzl-public-datasets-bitnet-ternary/1.0"

DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$DOWNLOAD_DIR/packed" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$REVISION"

check_sha() {
  printf '%s  %s\n' "$1" "$2" | sha256sum --check --status || {
    echo "FATAL: SHA-256 mismatch for $2 (expected $1)" >&2
    exit 1
  }
}

fetch_small() {
  local url="$1" out="$2" sha="$3"
  if [ ! -s "$out" ] || ! printf '%s  %s\n' "$sha" "$out" | sha256sum --check --status; then
    curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
      --max-time 180 --max-filesize 200000 --user-agent "$UA" --output "$out.part" "$url"
    mv "$out.part" "$out"
  fi
  check_sha "$sha" "$out"
  echo "ok $(basename "$out") sha256=$sha"
}

fetch_small "$BASE_URL/LICENSE" "$DOWNLOAD_DIR/LICENSE" "$LICENSE_SHA256"
fetch_small "$BASE_URL/config.json" "$DOWNLOAD_DIR/config.json" "$CONFIG_SHA256"
fetch_small "$BASE_URL/README.md" "$DOWNLOAD_DIR/README.md" "$CARD_SHA256"
grep -q "^MIT License" "$DOWNLOAD_DIR/LICENSE" || { echo "FATAL: LICENSE is not MIT" >&2; exit 1; }
grep -q "^license: mit" "$DOWNLOAD_DIR/README.md" || { echo "FATAL: model card license is not mit" >&2; exit 1; }

# fetch_range URL START END_INCLUSIVE OUT: resumable byte-range fetch. Partial
# data is appended and the next attempt requests only the missing tail.
# --max-filesize rejects a server that ignores Range and sends the whole file.
fetch_range() {
  local url="$1" start="$2" end="$3" out="$4"
  local size=$((end - start + 1))
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" -eq "$size" ]; then
    return 0
  fi
  local part="$out.part" chunk="$out.chunk"
  touch "$part"
  local attempt=0 have
  while :; do
    have="$(stat -c %s "$part")"
    if [ "$have" -eq "$size" ]; then break; fi
    if [ "$have" -gt "$size" ]; then
      echo "WARN: oversize partial $part ($have > $size); restarting" >&2
      : > "$part"; have=0
    fi
    attempt=$((attempt + 1))
    if [ "$attempt" -gt 12 ]; then
      echo "FATAL: range fetch failed after retries: $out" >&2
      exit 1
    fi
    rm -f "$chunk"
    local code=0 http
    http="$(curl --fail --silent --show-error --location \
      --range "$((start + have))-$end" --max-filesize "$((size - have + 1024))" \
      --speed-limit 1024 --speed-time 120 --connect-timeout 30 \
      --user-agent "$UA" --write-out '%{http_code}' --output "$chunk" "$url")" || code=$?
    if [ -s "$chunk" ]; then
      if [ "$http" = "206" ]; then
        cat "$chunk" >> "$part"
      else
        echo "WARN: unexpected HTTP $http for range request; discarding chunk" >&2
      fi
    fi
    rm -f "$chunk"
    if [ "$code" -ne 0 ] || [ "$http" != "206" ]; then
      echo "retry attempt=$attempt curl_exit=$code http=$http have=$(stat -c %s "$part")/$size $(basename "$out")" >&2
      sleep $((attempt < 6 ? attempt * 5 : 30))
    fi
  done
  mv "$part" "$out"
}

header="$DOWNLOAD_DIR/safetensors_header.bin"
if [ -f "$header" ] && ! printf '%s  %s\n' "$HEADER_SHA256" "$header" | sha256sum --check --status; then
  rm -f "$header"
fi
fetch_range "$MODEL_URL" 0 $((HEADER_BYTES - 1)) "$header"
check_sha "$HEADER_SHA256" "$header"
echo "ok safetensors header bytes=$HEADER_BYTES model_bytes=$MODEL_BYTES"

plan="$DOWNLOAD_DIR/plan.tsv"
python3 -I "$RECIPE_DIR/scripts/bitnet_ternary.py" plan --header "$header" --out "$plan"
plan_bytes="$(awk -F'\t' '{s += $4} END {print s}' "$plan")"
if [ "$plan_bytes" != "$EXPECTED_PACKED_BYTES" ]; then
  echo "FATAL: planned packed bytes $plan_bytes != $EXPECTED_PACKED_BYTES" >&2
  exit 1
fi

n=0
while IFS=$'\t' read -r name start end size; do
  n=$((n + 1))
  if [ "$end" -ge "$MODEL_BYTES" ]; then echo "FATAL: range beyond file end for $name" >&2; exit 1; fi
  fetch_range "$MODEL_URL" "$start" "$end" "$DOWNLOAD_DIR/packed/$name.u8"
  echo "fetched $n/56 $name bytes=$size range=$start-$end"
done < "$plan"

python3 -I "$RECIPE_DIR/scripts/bitnet_ternary.py" validate \
  --download-dir "$DOWNLOAD_DIR" --pins "$RECIPE_DIR/scripts/packed_sha256.tsv"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
