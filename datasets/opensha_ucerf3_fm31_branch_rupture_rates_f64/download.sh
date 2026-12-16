#!/usr/bin/env bash
# Download the pinned UCERF3 full compound fault-system-solution ZIP (OpenSHA
# project mirror of Zenodo 10.5281/zenodo.5519802) and validate it.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="opensha_ucerf3_fm31_branch_rupture_rates_f64"
DOWNLOAD_DIR="$REPO_ROOT/$DATA_DIR/downloads/$DATASET_ID"
LOG_DIR="$REPO_ROOT/$DATA_DIR/logs/$DATASET_ID"
ARCHIVE_URL="https://data.opensha.org/ftp/ucerf3_erf/full_ucerf3_compound_sol.zip"
ARCHIVE_NAME="full_ucerf3_compound_sol.zip"
ARCHIVE_BYTES=849043240
# Whole-archive SHA-256; empty until pinned from the first validated download
# (the central-directory SHA-256 and all 72 selected member CRC32s are pinned already).
ARCHIVE_SHA256="a4282c6caeebbba0774a4697af65c25b49d3ba04d6dca918bac59649a8833147"
UA="openzl-public-datasets-ucerf3-rates/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

archive="$DOWNLOAD_DIR/$ARCHIVE_NAME"
part="$archive.part"

if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
  rm -f "$archive" "$part"
fi

if [ -f "$archive" ] && [ "$(stat -c %s "$archive")" != "$ARCHIVE_BYTES" ]; then
  echo "existing archive has wrong size; discarding"
  rm -f "$archive"
fi

if [ ! -f "$archive" ]; then
  if [ -f "$part" ] && [ "$(stat -c %s "$part")" -gt "$ARCHIVE_BYTES" ]; then
    echo "partial file larger than expected; discarding"
    rm -f "$part"
  fi
  if [ -f "$part" ] && [ "$(stat -c %s "$part")" = "$ARCHIVE_BYTES" ]; then
    echo "partial file already complete"
  else
    echo "fetching $ARCHIVE_URL"
    curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" --output "$part" "$ARCHIVE_URL"
  fi
  actual="$(stat -c %s "$part")"
  if [ "$actual" != "$ARCHIVE_BYTES" ]; then
    echo "FATAL: downloaded $actual bytes, expected $ARCHIVE_BYTES" >&2
    exit 1
  fi
  mv "$part" "$archive"
else
  echo "cache_hit path=$archive"
fi

python3 -I "$RECIPE_DIR/scripts/ucerf3_rates.py" validate-download \
  --archive "$archive" \
  --pins "$RECIPE_DIR/scripts/selected_members.tsv" \
  --expected-sha256 "$ARCHIVE_SHA256"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
