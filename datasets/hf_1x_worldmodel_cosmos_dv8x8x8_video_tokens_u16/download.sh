#!/usr/bin/env bash
# Fetch the dataset card, the train_v2.0 metadata, the official decoder example
# (format evidence) and four evenly spaced train_v2.0 Cosmos DV8x8x8 token
# shards (video_{0,33,66,99}.bin) from 1x-technologies/world_model_tokenized_data
# at a pinned revision. Shards are pinned by size and LFS SHA-256 and then
# range-checked (every int32 value in 0..63999). Nothing else is fetched:
# no robot_states, no segment_idx, no v1.1 MAGVIT2 tokens, no raw-video repo.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_1x_worldmodel_cosmos_dv8x8x8_video_tokens_u16"
REVISION="42e3e12fff6848b511583ba6e8afa7f82ef9014e"
BASE="https://huggingface.co/datasets/1x-technologies/world_model_tokenized_data/resolve/$REVISION"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY="$RECIPE_DIR/scripts/cosmos_tokens.py"
UA="openzl-public-datasets-1x-cosmos/1.0"

mkdir -p "$DL" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$REVISION"

python3 -I "$PY" selftest

fetch_small() {  # repo_path local_name sha256
  local url="$BASE/$1" out="$DL/$2" sha="$3"
  if [ -f "$out" ] && printf '%s  %s\n' "$sha" "$out" | sha256sum --check --status; then
    echo "cache_hit $2"
    return 0
  fi
  rm -f "$out" "$out.part"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 120 --max-filesize 1000000 --user-agent "$UA" --output "$out.part" "$url"
  if ! printf '%s  %s\n' "$sha" "$out.part" | sha256sum --check --status; then
    echo "FATAL: SHA-256 mismatch for $url (got $(sha256sum "$out.part" | cut -d' ' -f1))" >&2
    rm -f "$out.part"
    exit 1
  fi
  mv "$out.part" "$out"
  echo "fetched $2"
}

# 1. Licence / format evidence and per-shard metadata (all SHA-256 pinned).
fetch_small "README.md" "README.md" "01e26771faeb9eef7e2a7151af92ccdeb0a530e528b026caf4a5e60f8de1cac0"
fetch_small "cosmos_video_decoder.py" "cosmos_video_decoder.py" "c5179ba5bfe7104ae90f5dadb130496bed5be3b6b00d8050446d657b2139d39d"
fetch_small "train_v2.0/metadata.json" "metadata.json" "f062b58aeb7b74bf9ba8783e68329b6f26d0adf72af1e658e653cd7e47dcbf63"
fetch_small "train_v2.0/metadata/metadata_0.json" "metadata_0.json" "67437bb0f484c311ea889d005b60ee09c05570731ce503a37e9cb190f1b3c854"
fetch_small "train_v2.0/metadata/metadata_33.json" "metadata_33.json" "3fa966f32d5a8209ebec32ca4f8f83ae7611233b17959a2548e79be8709e6723"
fetch_small "train_v2.0/metadata/metadata_66.json" "metadata_66.json" "072085679f747431c6c0202f4901193acd5887c949ab175e917d54b8e233624e"
fetch_small "train_v2.0/metadata/metadata_99.json" "metadata_99.json" "7414c0b21fb61721403188adc459570aa7f9f13749f9e162a161866b42f14ae1"
python3 -I "$PY" check-meta --dl "$DL"

# 2. Token shards: shard bytes sha256 (LFS oid).
SHARD_SPECS=(
  "0 81358848 c8be763868398ec848abc115e1dd3860ff83266390b4f622e13e7e719d6066e2"
  "33 81358848 218ff6972d217bf58e4caa3269606771ca122663d0c9e5f52d6f90996a33c657"
  "66 81358848 f2becdbceab8d5e6496e7896a89143bf974e33bbdeb77fca25199bf9742280d6"
  "99 81321984 c8a0dd6bc0d8b9f332c5bb26d3031cc4a2ff50cfd48fb8de29845197745d8f8a"
)
for spec in "${SHARD_SPECS[@]}"; do
  read -r k size sha <<<"$spec"
  url="$BASE/train_v2.0/videos/video_$k.bin"
  out="$DL/video_$k.bin"
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$size" ]; then
    echo "video_$k.bin present; re-checking SHA-256"
  else
    rm -f "$out"
    code="$(curl --silent --location --range 0-0 --max-time 60 --user-agent "$UA" \
      --output /dev/null --write-out '%{http_code}' "$url" || true)"
    case "$code" in 200|206) echo "liveness_ok video_$k.bin http=$code" ;; *) echo "FATAL: liveness check for $url returned HTTP $code" >&2; exit 1 ;; esac
    if [ -f "$out.part" ] && [ "$(stat -c %s "$out.part")" -gt "$size" ]; then
      rm -f "$out.part"
    fi
    curl --fail --location -C - --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --silent --show-error \
      --user-agent "$UA" --output "$out.part" "$url"
    got="$(stat -c %s "$out.part")"
    if [ "$got" != "$size" ]; then
      echo "FATAL: video_$k.bin is $got bytes, expected $size (partial kept for resume)" >&2
      exit 1
    fi
    mv "$out.part" "$out"
  fi
  if ! printf '%s  %s\n' "$sha" "$out" | sha256sum --check --status; then
    echo "FATAL: video_$k.bin SHA-256 mismatch; deleting" >&2
    rm -f "$out"
    exit 1
  fi
  echo "sha_ok video_$k.bin bytes=$size sha256=$sha"
  python3 -I "$PY" check-shard --dl "$DL" --shard "$k"
done

echo "download_bytes_on_disk=$(du -sb "$DL" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
