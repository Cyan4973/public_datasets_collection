#!/usr/bin/env bash
# Fetch the commaVQ dataset card, _info.json and the first shard
# data-0000.tar.gz (2,500 one-minute segments) from the official commaai
# Hugging Face repository at a pinned revision. The shard is pinned by size and
# LFS SHA-256; anything else is rejected.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="commaai_commavq_driving_video_vq_tokens_i16"
REVISION="40c2c5365e32a225bd9fbd8a52cb404d788da24a"
BASE="https://huggingface.co/datasets/commaai/commavq"
SHARD_URL="$BASE/resolve/$REVISION/data-0000.tar.gz"
SHARD_BYTES=516063001
SHARD_SHA256="dde70cd3bd6905047e1e4d3e7e6e4fd281eb5d79912f951523e1d217215e84d8"
CARD_SHA256="6b071f2834f0de4e319e221ab6e10c4f3480ae69878ec4f413b83b72df7c3d6e"
INFO_SHA256="4ee222bbc6d00dcd67e1ca87b11cc1a2b8174edd144dd0903ab23c5dcfab8439"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY="$RECIPE_DIR/scripts/commavq.py"
UA="openzl-public-datasets-commavq/1.0"

mkdir -p "$DL" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$REVISION"

python3 -I "$PY" selftest

fetch_small() {  # url output sha256
  local url="$1" out="$2" sha="$3"
  if [ -f "$out" ] && printf '%s  %s\n' "$sha" "$out" | sha256sum --check --status; then
    echo "cache_hit ${out#"$DATA_ROOT/"}"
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
  echo "fetched ${out#"$DATA_ROOT/"}"
}

# 1. License / identity evidence at the pinned revision.
fetch_small "$BASE/raw/$REVISION/README.md" "$DL/README.md" "$CARD_SHA256"
fetch_small "$BASE/raw/$REVISION/_info.json" "$DL/_info.json" "$INFO_SHA256"
python3 -I "$PY" check-card --readme "$DL/README.md" --info "$DL/_info.json"

# 2. The shard.
shard="$DL/data-0000.tar.gz"
if [ -f "$shard" ] && [ "$(stat -c %s "$shard")" = "$SHARD_BYTES" ]; then
  echo "shard present; re-checking SHA-256"
else
  rm -f "$shard"
  # liveness: one-byte range GET
  code="$(curl --silent --location --range 0-0 --max-time 60 --user-agent "$UA" \
    --output /dev/null --write-out '%{http_code}' "$SHARD_URL" || true)"
  case "$code" in 200|206) echo "liveness_ok http=$code" ;; *) echo "FATAL: shard liveness check returned HTTP $code" >&2; exit 1 ;; esac
  if [ -f "$shard.part" ] && [ "$(stat -c %s "$shard.part")" -gt "$SHARD_BYTES" ]; then
    rm -f "$shard.part"
  fi
  curl --fail --location -C - --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 --silent --show-error \
    --user-agent "$UA" --output "$shard.part" "$SHARD_URL"
  got="$(stat -c %s "$shard.part")"
  if [ "$got" != "$SHARD_BYTES" ]; then
    echo "FATAL: shard is $got bytes, expected $SHARD_BYTES (partial kept for resume)" >&2
    exit 1
  fi
  mv "$shard.part" "$shard"
fi
if ! printf '%s  %s\n' "$SHARD_SHA256" "$shard" | sha256sum --check --status; then
  echo "FATAL: shard SHA-256 mismatch; deleting" >&2
  rm -f "$shard"
  exit 1
fi
echo "shard_ok bytes=$SHARD_BYTES sha256=$SHARD_SHA256"

# 3. Semantic check: the first token members parse as (1200,8,16) '<i2' in 0..1023.
python3 -I "$PY" check-archive --archive "$shard"

echo "download_bytes_on_disk=$(du -sb "$DL" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
