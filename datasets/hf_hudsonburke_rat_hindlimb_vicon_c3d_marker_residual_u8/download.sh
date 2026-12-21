#!/usr/bin/env bash
# Download the pinned subset of unlabelled Vicon Walk-trial C3D files listed in
# sources.tsv, plus the dataset card (licence evidence), from the Hugging Face
# dataset hudsonburke/rat-hindlimb-mocap at a fixed revision.
# Per file: resumable curl (stall-bounded, no --max-time), exact size and
# SHA-256 (HF LFS oid) check. Afterwards every file is parsed (C3D header and
# parameter section, float format, POINT:SCALE -0.01, 200 Hz, unlabelled '*N'
# POINT:LABELS, complete data section); invalid files are removed and the
# script fails.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_hudsonburke_rat_hindlimb_vicon_c3d_marker_residual_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
UA="openzl-public-datasets-ratmocap/1.0"
export PYTHONDONTWRITEBYTECODE=1

REV="48478107212aaa6f608ca19ec4d944cfed7e139a"
BASE="https://huggingface.co/datasets/hudsonburke/rat-hindlimb-mocap/resolve/$REV"
CARD_BYTES=12311
CARD_SHA256="f593642a320ccae91d49ce08ed5aa271a27485cba2b69b7cc681d9dbbc5741bf"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$REV"

size_of() { stat -L -c %s "$1"; }
sha_of() { sha256sum "$1" | awk '{print $1}'; }

# 1. Dataset card: front matter 'license: mit'.
card="$DOWNLOAD_DIR/README.md"
if [ -f "$card" ] && [ "$(size_of "$card")" = "$CARD_BYTES" ] && [ "$(sha_of "$card")" = "$CARD_SHA256" ]; then
  echo "cache_hit file=README.md"
else
  rm -f "$card" "$card.part"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --retry-all-errors \
    --max-time 120 --max-filesize 1000000 --user-agent "$UA" --output "$card.part" "$BASE/README.md"
  if [ "$(size_of "$card.part")" != "$CARD_BYTES" ] || [ "$(sha_of "$card.part")" != "$CARD_SHA256" ]; then
    echo "FATAL: dataset card size/sha256 differ from pin" >&2
    rm -f "$card.part"; exit 1
  fi
  mv "$card.part" "$card"
fi
if ! head -n 12 "$card" | grep -qx 'license: mit'; then
  echo "FATAL: dataset card front matter lacks 'license: mit'" >&2
  exit 1
fi
echo "licence_ok card=README.md license=mit"

# 2. C3D trials (sources.tsv: path, size_bytes, sha256, ...).
n_total=$(($(wc -l < "$SOURCES") - 1))
bytes_total="$(tail -n +2 "$SOURCES" | awk -F'\t' '{s+=$2} END {printf "%d", s}')"
echo "sources files=$n_total bytes=$bytes_total"
i=0; fetched=0; hits=0
while IFS=$'\t' read -r path size sha _rest; do
  i=$((i + 1))
  dest="$DOWNLOAD_DIR/$path"
  part="$dest.part"
  mkdir -p "$(dirname "$dest")"
  if [ -f "$dest" ] && [ "$(size_of "$dest")" = "$size" ]; then
    hits=$((hits + 1))
    continue
  fi
  rm -f "$dest"
  if [ -f "$part" ] && [ "$(size_of "$part")" -gt "$size" ]; then rm -f "$part"; fi
  url="$BASE/$(python3 -I -c 'import sys,urllib.parse;print(urllib.parse.quote(sys.argv[1]))' "$path")"
  attempt=0
  while [ ! -f "$part" ] || [ "$(size_of "$part")" -lt "$size" ]; do
    attempt=$((attempt + 1))
    if [ "$attempt" -gt 6 ]; then
      echo "FATAL: $path still incomplete after 6 attempts; re-run to resume" >&2
      exit 1
    fi
    curl --fail --location --silent --show-error --globoff -C - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" --output "$part" "$url" \
      || { echo "curl exited non-zero for $path (attempt $attempt)"; sleep 5; }
  done
  if [ "$(size_of "$part")" != "$size" ] || [ "$(sha_of "$part")" != "$sha" ]; then
    echo "FATAL: $path size/sha256 mismatch; removed" >&2
    rm -f "$part"; exit 1
  fi
  mv "$part" "$dest"
  fetched=$((fetched + 1))
  if [ $((fetched % 100)) = 0 ]; then echo "progress fetched=$fetched cache_hits=$hits of=$n_total"; fi
done < <(tail -n +2 "$SOURCES")
echo "fetch_done fetched=$fetched cache_hits=$hits files=$n_total"

# 3. Semantic validation of every file (size, sha256, C3D structure).
python3 -I "$RECIPE_DIR/scripts/c3d.py" check-all "$DOWNLOAD_DIR" "$SOURCES"

echo "[$(date -Is)] download done dataset=$DATASET_ID files=$n_total bytes=$((bytes_total + CARD_BYTES))"
