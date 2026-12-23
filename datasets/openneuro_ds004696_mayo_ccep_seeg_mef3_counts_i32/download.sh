#!/usr/bin/env bash
# Fetch the CC0 dataset_description.json, the 8 channels.tsv files and, for
# the 24 selected SEEG channels, their MEF 3.0 .tmet/.tidx/.tdat files from
# OpenNeuro ds004696 v1.0.1. Every object is pinned in files.tsv by S3 key,
# versionId, byte size and MD5 (single-part ETag). Nothing else is fetched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="openneuro_ds004696_mayo_ccep_seeg_mef3_counts_i32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE_URL="https://s3.amazonaws.com/openneuro.org"
TOOL="$RECIPE_DIR/scripts/ds004696_mef.py"
FILES="$RECIPE_DIR/files.tsv"
UA="openzl-public-datasets-ds004696/1.0"
EXPECTED_FILES=81
EXPECTED_BYTES=217082327

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

CURL=(curl --fail --silent --show-error --location --retry 10 --retry-delay 5
  --retry-all-errors --speed-limit 1024 --speed-time 120 --user-agent "$UA")

python3 -I "$TOOL" selftest

files=0
bytes=0
while IFS=$'\t' read -r kind subject channel key version_id size md5; do
  [[ "$kind" == "kind" || -z "$kind" ]] && continue
  files=$((files + 1))
  bytes=$((bytes + size))
  target="$DOWNLOAD_DIR/${key#ds004696/}"
  mkdir -p "$(dirname "$target")"
  if [[ -f "$target" && "$(stat -c %s "$target")" == "$size" \
        && "$(md5sum "$target" | awk '{print $1}')" == "$md5" ]]; then
    echo "ok (cached) $kind $subject $channel"
  else
    rm -f "$target"
    # A complete or oversized leftover .part cannot be resumed (HTTP 416).
    if [[ -f "$target.part" && "$(stat -c %s "$target.part")" -ge "$size" ]]; then
      rm -f "$target.part"
    fi
    "${CURL[@]}" -C - --max-filesize "$((size + 1))" --output "$target.part" \
      "$BASE_URL/$key?versionId=$version_id"
    if [[ "$(stat -c %s "$target.part")" != "$size" \
          || "$(md5sum "$target.part" | awk '{print $1}')" != "$md5" ]]; then
      echo "size/MD5 mismatch for $key" >&2
      rm -f "$target.part"
      exit 1
    fi
    mv "$target.part" "$target"
    echo "fetched $kind $subject $channel bytes=$size"
  fi
  # Semantic checks: CC0 description, SEEG/good channel status, MEF 3.0
  # little-endian unencrypted headers, fs 2048 Hz, ucf 0.2658386864277569 uV,
  # single contiguous segment, tidx CRC/size, lossless first RED block.
  if [[ "$kind" == "channels_tsv" || "$kind" == "dataset_description" ]]; then
    python3 -I "$TOOL" check-file --kind "$kind" --path "$target"
  else
    python3 -I "$TOOL" check-file --kind "$kind" --path "$target" --subject "$subject" --channel "$channel"
  fi
done < "$FILES"

# Cross-check: every selected channel must be SEEG/good in its channels.tsv.
while IFS=$'\t' read -r subject channel _rest; do
  [[ "$subject" == "subject" || -z "$subject" ]] && continue
  python3 -I "$TOOL" check-file --kind channels_tsv --channel "$channel" \
    --path "$DOWNLOAD_DIR/$subject/ses-ieeg01/ieeg/${subject}_ses-ieeg01_task-ccep_run-01_channels.tsv" >/dev/null
done < "$RECIPE_DIR/selection.tsv"

if [[ "$files" -ne "$EXPECTED_FILES" || "$bytes" -ne "$EXPECTED_BYTES" ]]; then
  echo "expected $EXPECTED_FILES files / $EXPECTED_BYTES bytes, files.tsv gave $files / $bytes" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$files bytes=$bytes"
