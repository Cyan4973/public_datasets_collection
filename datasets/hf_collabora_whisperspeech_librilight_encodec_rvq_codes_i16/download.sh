#!/usr/bin/env bash
# Fetch the WhisperSpeech Libri-Light dataset card and the leading 2 MiB byte
# range of 100 pinned EnCodec-token shards (96 evenly spaced over the 534
# librilight-large-wo6454 shards, 4 over the 16 librilight-large-6454 shards)
# from the collabora/whisperspeech-librilight Hugging Face repository at a
# pinned revision. Each range must come back as HTTP 206 with the pinned total
# shard size, start with a valid ustar header, and walk as '<i2' (4, T) NPY
# token members; anything else is rejected.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_collabora_whisperspeech_librilight_encodec_rvq_codes_i16"
REVISION="a50716b26a8b6acd110c462003ceb0ec0da4d7cc"
BASE="https://huggingface.co/datasets/collabora/whisperspeech-librilight"
CARD_SHA256="d10c8cca5e365039c2acc13116d294a87bd245bc7ad817f8a8b85c08d659e8df"
RANGE_BYTES=2097152
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY="$RECIPE_DIR/scripts/atoks.py"
SHARDS="$RECIPE_DIR/scripts/shards.tsv"
UA="openzl-public-datasets-whisperspeech-atoks/1.0"

mkdir -p "$DL" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$REVISION"

python3 -I "$PY" selftest

# 1. Dataset card (license evidence) at the pinned revision.
card="$DL/README.md"
if ! { [ -f "$card" ] && printf '%s  %s\n' "$CARD_SHA256" "$card" | sha256sum --check --status; }; then
  rm -f "$card" "$card.part"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 120 --max-filesize 100000 --user-agent "$UA" --output "$card.part" \
    "$BASE/raw/$REVISION/README.md"
  if ! printf '%s  %s\n' "$CARD_SHA256" "$card.part" | sha256sum --check --status; then
    echo "FATAL: dataset card SHA-256 mismatch (got $(sha256sum "$card.part" | cut -d' ' -f1))" >&2
    exit 1
  fi
  mv "$card.part" "$card"
fi
python3 -I "$PY" check-card --readme "$card"

# 2. Leading byte range of each pinned shard.
n_ok=0
while IFS=$'\t' read -r subset num rpath size sha; do
  [ "$subset" = "subset" ] && continue
  name="$(basename "$rpath" .tar.gz).head2MiB.tar"
  out="$DL/$name"
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$RANGE_BYTES" ] \
     && python3 -I "$PY" check-range --file "$out" --subset "$subset" >/dev/null 2>&1; then
    echo "cache_hit $name"
    n_ok=$((n_ok + 1))
    continue
  fi
  rm -f "$out" "$out.part" "$out.hdr"
  url="$BASE/resolve/$REVISION/$rpath"
  curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 --range "0-$((RANGE_BYTES - 1))" \
    --user-agent "$UA" --dump-header "$out.hdr" --output "$out.part" "$url"
  status="$(grep -E '^HTTP/' "$out.hdr" | tail -n 1 | awk '{print $2}')"
  crange="$(grep -i '^content-range:' "$out.hdr" | tail -n 1 | tr -d '\r' | awk '{print $2, $3}')"
  if [ "$status" != "206" ] || [ "$crange" != "bytes 0-$((RANGE_BYTES - 1))/$size" ]; then
    echo "FATAL: $rpath: expected HTTP 206 'bytes 0-$((RANGE_BYTES - 1))/$size', got status=$status range='$crange'" >&2
    rm -f "$out.part"
    exit 1
  fi
  python3 -I "$PY" check-range --file "$out.part" --subset "$subset"
  mv "$out.part" "$out"
  rm -f "$out.hdr"
  n_ok=$((n_ok + 1))
  echo "fetched $name total_shard_bytes=$size"
done < "$SHARDS"

if [ "$n_ok" != 100 ]; then
  echo "FATAL: expected 100 ranges, have $n_ok" >&2
  exit 1
fi
(cd "$DL" && sha256sum -- *.head2MiB.tar > ranges.sha256.tmp && mv ranges.sha256.tmp ranges.sha256)
echo "ranges_ok count=$n_ok range_bytes=$RANGE_BYTES"
echo "download_bytes_on_disk=$(du -sb "$DL" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
