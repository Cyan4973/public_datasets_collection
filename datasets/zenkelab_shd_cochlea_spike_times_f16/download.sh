#!/usr/bin/env bash
# Download the Spiking Heidelberg Digits (SHD v1.0) train and test HDF5 files
# from the official Zenke Lab host, plus the upstream README (license
# evidence) and md5sums.txt.  Nothing else is fetched: no SSC files, no
# hd_audio.tar.gz, no .zip duplicates.
#
#   https://zenkelab.org/datasets/shd/README.md       4,735 B  sha256-pinned
#   https://zenkelab.org/datasets/shd/md5sums.txt       ~250 B  entries checked
#   https://zenkelab.org/datasets/shd/shd_train.h5.gz 130,839,480 B  md5 d47c9825...
#   https://zenkelab.org/datasets/shd/shd_test.h5.gz   38,137,408 B  md5 3062a80e...
#
# The .gz files are fetched resumably (curl -C - into .part, stall-based
# abort, no --max-time), then checked for pinned size, md5, gzip ISIZE, and an
# HDF5 superblock v0 with the pinned end-of-file address in the first
# decompressed bytes.  Re-runs skip files that already validate.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="zenkelab_shd_cochlea_spike_times_f16"
BASE_URL="https://zenkelab.org/datasets/shd"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
VALIDATE=(python3 -I "$RECIPE_DIR/scripts/validate_download.py")
UA="openzl-public-datasets/1.0 ($DATASET_ID)"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

CURL=(curl --globoff --fail --silent --show-error --location --retry 10 --retry-delay 5
      --retry-all-errors --connect-timeout 30 --speed-limit 1024 --speed-time 120 --user-agent "$UA")

fetch_small() {
  local name="$1" kind="$2"
  local target="$DOWNLOAD_DIR/$name"
  rm -f "$target.part"
  "${CURL[@]}" --max-filesize 1000000 --output "$target.part" "$BASE_URL/$name"
  "${VALIDATE[@]}" "$kind" "$target.part"
  mv "$target.part" "$target"
}

fetch_gz() {
  local split="$1" name="$2" size="$3"
  local target="$DOWNLOAD_DIR/$name"
  if [[ -f "$target" ]] && "${VALIDATE[@]}" gz "$split" "$target"; then
    echo "skip valid $name"
    return 0
  fi
  rm -f "$target"
  if [[ -f "$target.part" && "$(stat -c %s "$target.part")" -gt "$size" ]]; then
    echo "oversized partial $name; restarting" >&2
    rm -f "$target.part"
  fi
  local attempt
  for attempt in 1 2 3 4 5; do
    if [[ -f "$target.part" && "$(stat -c %s "$target.part")" == "$size" ]]; then
      break
    fi
    if "${CURL[@]}" -C - --output "$target.part" "$BASE_URL/$name"; then
      break
    fi
    echo "curl attempt $attempt for $name failed; resuming" >&2
    if [[ "$attempt" == 5 ]]; then
      echo "FATAL: could not download $name" >&2
      exit 1
    fi
    sleep 10
  done
  if ! "${VALIDATE[@]}" gz "$split" "$target.part"; then
    echo "FATAL: $name failed validation; removing partial file" >&2
    rm -f "$target.part"
    exit 1
  fi
  mv "$target.part" "$target"
}

fetch_small README.md readme
fetch_small md5sums.txt md5sums
fetch_gz test shd_test.h5.gz 38137408
fetch_gz train shd_train.h5.gz 130839480

echo "[$(date -Is)] download inventory:"
ls -l "$DOWNLOAD_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
