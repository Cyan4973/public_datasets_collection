#!/usr/bin/env bash
# Fetch ONLY the 168 '*_proj.weight' tensors of the pinned
# SpectraSuite/QuantLM_390M_4bit_Unpacked model.safetensors by HTTP byte ranges
# (578,813,952 bytes of the 784,984,216-byte file; embed_tokens, lm_head and
# the RMSNorm weights are never fetched), plus pinned license/config metadata,
# then validate every tensor against the 4-bit group-128 lattice (<= 16 distinct
# words per 128-value run along the input dimension).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_spectrasuite_quantlm_390m_4bit_proj_f16"
REPO="SpectraSuite/QuantLM_390M_4bit_Unpacked"
REVISION="827419f57e01dd4d567429ca4359bd6035a139a5"
BASE_URL="https://huggingface.co/$REPO/resolve/$REVISION"
MODEL_URL="$BASE_URL/model.safetensors"
API_URL="https://huggingface.co/api/models/$REPO/revision/$REVISION?blobs=true"
MODEL_BYTES=784984216
MODEL_LFS_SHA256="ff33ae258f33b9615883c2b7b4cf3e7d1052f5aebeba1718caf75b0f4b95eddd"
HEADER_BYTES=24728  # u64 length (24720) + JSON header
HEADER_SHA256="e07061a0c674d4e0aefee79c23a1dbfd98c9fbac573f22fcfce554e203d5350f"
CARD_SHA256="3c009d64c1deee8706e3b3fef24d73d6ea4019893be56c61dd65abee8d5d0dba"
CONFIG_SHA256="66d5647a5abfdb7faff6160c4258cf711780e9a566f7b93c1f1d43a5c281dd13"
EXPECTED_TENSOR_BYTES=578813952
UA="openzl-public-datasets-quantlm390m-4bit/1.0"
PY="$RECIPE_DIR/scripts/quantlm.py"

DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$DOWNLOAD_DIR/tensors" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$REVISION"

check_sha() {
  printf '%s  %s\n' "$1" "$2" | sha256sum --check --status || {
    echo "FATAL: SHA-256 mismatch for $2 (expected $1)" >&2
    exit 1
  }
}

fetch_small() {  # url out sha256
  local url="$1" out="$2" sha="$3"
  if [ ! -s "$out" ] || ! printf '%s  %s\n' "$sha" "$out" | sha256sum --check --status; then
    curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
      --max-time 180 --max-filesize 200000 --user-agent "$UA" --output "$out.part" "$url"
    mv "$out.part" "$out"
  fi
  check_sha "$sha" "$out"
  echo "ok $(basename "$out") sha256=$sha"
}

# 1. Hub API for the pinned revision (dynamic counters: checked semantically).
API_JSON="$DOWNLOAD_DIR/hub_api_revision.json"
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
  --max-time 120 --max-filesize 1000000 --user-agent "$UA" --output "$API_JSON.part" "$API_URL"
python3 -I - "$API_JSON.part" "$REVISION" "$MODEL_BYTES" "$MODEL_LFS_SHA256" <<'EOF'
import json, sys
path, rev, size, sha = sys.argv[1], sys.argv[2], int(sys.argv[3]), sys.argv[4]
d = json.load(open(path))
assert d.get("sha") == rev, f"API revision {d.get('sha')} != {rev}"
assert d.get("gated") in (False, None) and not d.get("private"), "repository is gated or private"
assert (d.get("cardData") or {}).get("license") == "apache-2.0", "cardData.license is not apache-2.0"
blobs = {s["rfilename"]: s for s in d["siblings"]}
lfs = blobs["model.safetensors"]["lfs"]
assert lfs["sha256"] == sha and int(lfs["size"]) == size, "model.safetensors LFS pointer changed"
print("hub API ok: revision pinned, apache-2.0, not gated, LFS sha256/size match")
EOF
mv "$API_JSON.part" "$API_JSON"

# 2. License / architecture evidence from THIS repository (390M card).
fetch_small "$BASE_URL/README.md" "$DOWNLOAD_DIR/README.md" "$CARD_SHA256"
grep -q '^license: apache-2.0$' "$DOWNLOAD_DIR/README.md" || { echo "FATAL: model card license is not apache-2.0" >&2; exit 1; }
grep -q 'unpacked to FP16 format' "$DOWNLOAD_DIR/README.md" || { echo "FATAL: model card does not describe the FP16 unpacked release" >&2; exit 1; }
grep -q '^# QuantLM 390M 4 bit$' "$DOWNLOAD_DIR/README.md" || { echo "FATAL: model card is not the QuantLM 390M 4-bit card" >&2; exit 1; }
fetch_small "$BASE_URL/config.json" "$DOWNLOAD_DIR/config.json" "$CONFIG_SHA256"

# fetch_range URL START END_INCLUSIVE OUT: resumable byte-range fetch. Partial
# data is appended and the next attempt requests only the missing tail.
# Only 206 answers are kept; --max-filesize rejects a server that ignores Range.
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

# 3. Liveness (one-byte range, following the CDN redirect).
probe_code="$(curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
  --max-time 60 --range 0-0 --user-agent "$UA" --output /dev/null --write-out '%{http_code}' "$MODEL_URL")"
[ "$probe_code" = "206" ] || { echo "FATAL: model URL does not honour Range (status $probe_code)" >&2; exit 1; }

# 4. safetensors header (u64 length + JSON), hash-pinned.
header="$DOWNLOAD_DIR/safetensors_header.bin"
if [ -f "$header" ] && ! printf '%s  %s\n' "$HEADER_SHA256" "$header" | sha256sum --check --status; then
  rm -f "$header"
fi
fetch_range "$MODEL_URL" 0 $((HEADER_BYTES - 1)) "$header"
check_sha "$HEADER_SHA256" "$header"
echo "ok safetensors header bytes=$HEADER_BYTES model_bytes=$MODEL_BYTES"

# 5. Plan and fetch the 168 projection tensors.
plan="$DOWNLOAD_DIR/plan.tsv"
python3 -I "$PY" plan --header "$header" > "$plan"
n_plan="$(wc -l < "$plan")"
plan_bytes="$(awk -F'\t' '{s += $4} END {print s}' "$plan")"
[ "$n_plan" = "168" ] || { echo "FATAL: planned $n_plan tensors, expected 168" >&2; exit 1; }
[ "$plan_bytes" = "$EXPECTED_TENSOR_BYTES" ] || { echo "FATAL: planned bytes $plan_bytes != $EXPECTED_TENSOR_BYTES" >&2; exit 1; }

n=0
while IFS=$'\t' read -r name start end size rel; do
  n=$((n + 1))
  if [ "$end" -ge "$MODEL_BYTES" ]; then echo "FATAL: range beyond file end for $name" >&2; exit 1; fi
  fetch_range "$MODEL_URL" "$start" "$end" "$DOWNLOAD_DIR/tensors/$rel"
  echo "fetched $n/168 $name bytes=$size range=$start-$end"
done < "$plan"

# 6. Semantic validation: exact size prod(shape)*2, finite binary16, <= 16
#    distinct words per 128-value group, >= 99.9% of groups on an integer
#    lattice |k| <= 8 of one step, and more than 16 distinct words per tensor.
python3 -I "$PY" validate --download-dir "$DOWNLOAD_DIR"

echo "downloaded bytes on disk: $(du -sb "$DOWNLOAD_DIR" | awk '{print $1}')"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
