#!/usr/bin/env bash
# Fetch the pinned Intel Prune-OFA 90%-sparse BERT-base checkpoint plus its
# model card, config and Hub API metadata (license evidence), then validate
# the checkpoint semantically (ZIP CRCs, restricted-unpickled state_dict,
# 72 FloatStorage encoder Linear weights at 0.900+/-0.002 sparsity).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_intel_pruneofa_bert_sparse90_encoder_linear_weights_f32"
REPO="Intel/bert-base-uncased-sparse-90-unstructured-pruneofa"
REVISION="57026fb76735296fb3ac0d6e9dc179af90fec55c"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-pruneofa-download/1.0"

MODEL_URL="https://huggingface.co/$REPO/resolve/$REVISION/pytorch_model.bin"
MODEL_BYTES=440512293
MODEL_SHA256="5e36a958e929f39ce58132dd48a322690963fe7ab7d779688c615b3faaf517ac"
CARD_URL="https://huggingface.co/$REPO/raw/$REVISION/README.md"
CARD_BYTES=7152
CARD_SHA256="5ddfc99f4fd1f2dbc493e6a6a4a7dac0f31d1e2446873990a4ef8ed69fa9720f"
CONFIG_URL="https://huggingface.co/$REPO/raw/$REVISION/config.json"
CONFIG_BYTES=656
CONFIG_SHA256="58fbbb1f2a01d29e3e3ad3c4e00d6c5e7f41afe30907a740014f43ff208ad130"
API_URL="https://huggingface.co/api/models/$REPO/revision/$REVISION?blobs=true"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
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
    --max-time 180 --user-agent "$UA" --output "$out.part" "$url"
  if ! file_ok "$out.part" "$bytes" "$sha"; then
    rm -f "$out.part"
    echo "pinned resource changed: $url" >&2
    exit 1
  fi
  mv "$out.part" "$out"
  echo "downloaded $(basename "$out") bytes=$bytes"
}

# 1. Hub API metadata for the pinned revision (dynamic fields such as download
#    counts change, so it is checked semantically rather than by hash).
API_JSON="$DOWNLOAD_DIR/hub_api_revision.json"
curl --fail --silent --show-error --location --retry 5 --retry-delay 2 --retry-all-errors \
  --max-time 120 --max-filesize 1000000 --user-agent "$UA" --output "$API_JSON.part" "$API_URL"
python3 -I - "$API_JSON.part" "$REVISION" "$MODEL_BYTES" "$MODEL_SHA256" <<'EOF'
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

# 2. Model card (license evidence) and config (architecture evidence).
fetch_small "$CARD_URL" "$DOWNLOAD_DIR/model_card.md" "$CARD_BYTES" "$CARD_SHA256"
grep -q '^license: apache-2.0$' "$DOWNLOAD_DIR/model_card.md" || { echo "model card license line missing" >&2; exit 1; }
fetch_small "$CONFIG_URL" "$DOWNLOAD_DIR/config.json" "$CONFIG_BYTES" "$CONFIG_SHA256"

# 3. The checkpoint: resumable, stall-bounded transfer into .part, then rename.
MODEL_FILE="$DOWNLOAD_DIR/pytorch_model.bin"
if file_ok "$MODEL_FILE" "$MODEL_BYTES" "$MODEL_SHA256"; then
  echo "reuse pytorch_model.bin bytes=$MODEL_BYTES"
else
  rm -f "$MODEL_FILE"
  if [[ -f "$MODEL_FILE.part" ]] && (( $(stat -c %s "$MODEL_FILE.part") > MODEL_BYTES )); then
    rm -f "$MODEL_FILE.part"
  fi
  curl --fail --show-error --location -C - --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
    --output "$MODEL_FILE.part" "$MODEL_URL"
  if ! file_ok "$MODEL_FILE.part" "$MODEL_BYTES" "$MODEL_SHA256"; then
    echo "pytorch_model.bin size/sha256 mismatch; removing partial file" >&2
    rm -f "$MODEL_FILE.part"
    exit 1
  fi
  mv "$MODEL_FILE.part" "$MODEL_FILE"
  echo "downloaded pytorch_model.bin bytes=$MODEL_BYTES"
fi

# 4. Semantic validation of the checkpoint contents.
python3 -I "$RECIPE_DIR/scripts/pruneofa.py" validate --download-dir "$DOWNLOAD_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
