#!/usr/bin/env bash
# Fetch ONLY the needed byte ranges of the pinned RedHatAI TinyLlama-1.1B
# 2:4-pruned checkpoint (never the full 2.2 GB pytorch_model.bin):
#   1. Hub API metadata, model card, config.json, recipe.yaml (license/provenance)
#   2. the last 64 KiB of pytorch_model.bin (ZIP EOCD + ZIP64 EOCD + central directory)
#   3. the data.pkl and byteorder member records (planned from the central directory)
#   4. the 22 model.layers.<L>.mlp.down_proj.weight storage member records
#      (planned from data.pkl via a restricted unpickler), ~507.5 MB
# Every range lands in a .part file, is checked for its exact byte length,
# then renamed. Members are CRC-32 checked and the 2:4 lattice is validated.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_redhatai_tinyllama_pruned24_down_proj_f16"
REPO="RedHatAI/TinyLlama-1.1B-Chat-v1.0-pruned2.4"
REVISION="25448498ef255a894a700033b95bf5ce14bce63b"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-tinyllama24-download/1.0"
PY="$RECIPE_DIR/scripts/tinyllama24.py"

MODEL_URL="https://huggingface.co/$REPO/resolve/$REVISION/pytorch_model.bin"
MODEL_BYTES=2200164718
MODEL_LFS_SHA256="713193f5316dfd143409c67532d10d8674100aa1082229273ddb2574525306e4"
TAIL_BYTES=65536
API_URL="https://huggingface.co/api/models/$REPO/revision/$REVISION?blobs=true"
CARD_URL="https://huggingface.co/$REPO/raw/$REVISION/README.md"
CARD_BYTES=2985
CARD_SHA256="560c85a80dfdbe9cbb3aaeec3e5078a946c5922688049aaaed31fa02c52450b8"
CONFIG_URL="https://huggingface.co/$REPO/raw/$REVISION/config.json"
CONFIG_BYTES=672
CONFIG_SHA256="0a4535f4e7e8a2f3c1b2cbc3e326c72bcc5ea9396e415767d1b3654817ef2733"
RECIPE_URL="https://huggingface.co/$REPO/raw/$REVISION/recipe.yaml"
RECIPE_BYTES=237
RECIPE_SHA256="e86d08968c6056e24f9f6a42c006a60a73ee49b766d257ee731e15da9aec3d21"

mkdir -p "$DOWNLOAD_DIR/ranges" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$REVISION"

file_ok() {  # path bytes sha256
  [[ -f "$1" ]] && [[ "$(stat -c %s "$1")" == "$2" ]] && [[ "$(sha256sum "$1" | awk '{print $1}')" == "$3" ]]
}

fetch_small() {  # url path bytes sha256
  local url="$1" out="$2" bytes="$3" sha="$4"
  if file_ok "$out" "$bytes" "$sha"; then
    echo "reuse $(basename "$out") bytes=$bytes"
    return
  fi
  rm -f "$out.part"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 2 --retry-all-errors \
    --max-time 180 --max-filesize 100000 --user-agent "$UA" --output "$out.part" "$url"
  if ! file_ok "$out.part" "$bytes" "$sha"; then
    rm -f "$out.part"
    echo "pinned resource changed: $url" >&2
    exit 1
  fi
  mv "$out.part" "$out"
  echo "downloaded $(basename "$out") bytes=$bytes"
}

# The pinned resolve URL answers 302 to a signed, short-lived (about 1 h)
# Hugging Face CDN URL. It is re-resolved for every ranged attempt, and the
# range is then requested from the CDN directly so --max-filesize applies to
# the payload rather than to the redirect body.
resolve_cdn() {
  local loc
  loc="$(curl --silent --show-error --retry 5 --retry-delay 2 --retry-all-errors --max-time 60 \
    --range 0-0 --user-agent "$UA" --output /dev/null --write-out '%{redirect_url}' "$MODEL_URL")" || return 1
  [[ "$loc" == https://* ]] || return 1
  printf '%s' "$loc"
}

# Ranged fetch of absolute bytes [start, end] of pytorch_model.bin into $out.
# Resumes a partial .part by requesting only the missing suffix; each attempt
# must answer 206 with exactly the requested length (guards against a server
# ignoring Range and streaming the full 2.2 GB file).
fetch_range() {  # start end out
  local start="$1" end="$2" out="$3"
  local want=$((end - start + 1))
  if [[ -f "$out" ]] && [[ "$(stat -c %s "$out")" == "$want" ]]; then
    echo "reuse $(basename "$out") bytes=$want"
    return
  fi
  rm -f "$out"
  local part="$out.part" chunk="$out.part.chunk" attempt have code rc cdn
  if [[ -f "$part" ]] && (( $(stat -c %s "$part") > want )); then rm -f "$part"; fi
  for attempt in $(seq 1 20); do
    have=0
    [[ -f "$part" ]] && have="$(stat -c %s "$part")"
    (( have == want )) && break
    rm -f "$chunk"
    rc=0
    cdn="$(resolve_cdn)" || cdn=""
    if [[ -z "$cdn" ]]; then
      echo "range $start-$end attempt $attempt: could not resolve CDN redirect; retrying" >&2
      sleep 10
      continue
    fi
    code="$(curl --fail --silent --show-error --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --max-filesize $((want - have + 1)) \
      --range "$((start + have))-$end" --user-agent "$UA" \
      --output "$chunk" --write-out '%{http_code}' "$cdn")" || rc=$?
    # Only bytes from a 206 Partial Content answer are kept; a stalled 206
    # transfer keeps its partial bytes and the next attempt resumes after them.
    if [[ "$code" == "206" ]] && [[ -f "$chunk" ]]; then
      cat "$chunk" >> "$part"
    fi
    if (( rc != 0 )) || [[ "$code" != "206" ]]; then
      echo "range $start-$end attempt $attempt: curl rc=$rc status=$code (have $have of $want); retrying" >&2
      sleep 5
    fi
    rm -f "$chunk"
    if [[ -f "$part" ]] && (( $(stat -c %s "$part") > want )); then
      echo "range $start-$end overran; discarding partial" >&2
      rm -f "$part"
    fi
  done
  if [[ ! -f "$part" ]] || [[ "$(stat -c %s "$part")" != "$want" ]]; then
    echo "failed to fetch exact range $start-$end ($want bytes) into $out" >&2
    exit 1
  fi
  mv "$part" "$out"
  echo "fetched $(basename "$out") range=$start-$end bytes=$want"
}

# 1. Hub API metadata for the pinned revision (dynamic counters, so checked
#    semantically rather than by hash).
API_JSON="$DOWNLOAD_DIR/hub_api_revision.json"
curl --fail --silent --show-error --location --retry 5 --retry-delay 2 --retry-all-errors \
  --max-time 120 --max-filesize 1000000 --user-agent "$UA" --output "$API_JSON.part" "$API_URL"
python3 -I - "$API_JSON.part" "$REVISION" "$MODEL_BYTES" "$MODEL_LFS_SHA256" <<'EOF'
import json, sys
path, rev, size, sha = sys.argv[1], sys.argv[2], int(sys.argv[3]), sys.argv[4]
d = json.load(open(path))
assert d.get("sha") == rev, f"API revision {d.get('sha')} != {rev}"
assert d.get("gated") in (False, None) and not d.get("private"), "repository is gated or private"
assert (d.get("cardData") or {}).get("license") == "apache-2.0", "cardData.license is not apache-2.0"
blobs = {s["rfilename"]: s for s in d["siblings"]}
lfs = blobs["pytorch_model.bin"]["lfs"]
assert lfs["sha256"] == sha and int(lfs["size"]) == size, "pytorch_model.bin LFS pointer changed"
print("hub API ok: revision pinned, apache-2.0, not gated, LFS sha256/size match")
EOF
mv "$API_JSON.part" "$API_JSON"

# 2. License / provenance evidence.
fetch_small "$CARD_URL" "$DOWNLOAD_DIR/model_card.md" "$CARD_BYTES" "$CARD_SHA256"
grep -q '^license: apache-2.0$' "$DOWNLOAD_DIR/model_card.md" || { echo "model card license line missing" >&2; exit 1; }
fetch_small "$CONFIG_URL" "$DOWNLOAD_DIR/config.json" "$CONFIG_BYTES" "$CONFIG_SHA256"
fetch_small "$RECIPE_URL" "$DOWNLOAD_DIR/recipe.yaml" "$RECIPE_BYTES" "$RECIPE_SHA256"
grep -q "mask_structure: '2:4'" "$DOWNLOAD_DIR/recipe.yaml" || { echo "recipe.yaml is not a 2:4 recipe" >&2; exit 1; }

# 3. Liveness + size check of the checkpoint URL (one-byte range, follows the CDN redirect).
probe_code="$(curl --fail --silent --show-error --location --retry 5 --retry-delay 2 --retry-all-errors \
  --max-time 60 --range 0-0 --user-agent "$UA" --output /dev/null --write-out '%{http_code}' "$MODEL_URL")"
[[ "$probe_code" == "206" ]] || { echo "checkpoint URL does not honour Range requests (status $probe_code)" >&2; exit 1; }

# 4. ZIP tail: EOCD, ZIP64 EOCD + locator, central directory.
fetch_range $((MODEL_BYTES - TAIL_BYTES)) $((MODEL_BYTES - 1)) "$DOWNLOAD_DIR/ranges/zip_tail.bin"

# 5. data.pkl and byteorder member records, planned from the central directory.
PLAN_META="$(python3 -I "$PY" plan-meta --download-dir "$DOWNLOAD_DIR")"
while read -r start end rel; do
  fetch_range "$start" "$end" "$DOWNLOAD_DIR/$rel"
done <<< "$PLAN_META"

# 6. The 22 down_proj storage member records, planned from data.pkl.
PLAN_TENSORS="$(python3 -I "$PY" plan-tensors --download-dir "$DOWNLOAD_DIR")"
n_ranges="$(wc -l <<< "$PLAN_TENSORS")"
[[ "$n_ranges" == "22" ]] || { echo "expected 22 down_proj ranges, planned $n_ranges" >&2; exit 1; }
while read -r start end rel; do
  fetch_range "$start" "$end" "$DOWNLOAD_DIR/$rel"
done <<< "$PLAN_TENSORS"

# 7. Semantic validation: CRC-32 per member, stored members, HalfStorage
#    [2048,5632] contiguous tensors, exact 2:4 zero lattice, finite values.
python3 -I "$PY" validate --download-dir "$DOWNLOAD_DIR"

echo "downloaded bytes on disk: $(du -sb "$DOWNLOAD_DIR" | awk '{print $1}')"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
