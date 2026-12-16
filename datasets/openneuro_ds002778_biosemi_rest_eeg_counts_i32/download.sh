#!/usr/bin/env bash
# Fetch the CC0 dataset_description.json and the 44 native BioSemi 24-bit
# resting-state BDF recordings of OpenNeuro ds002778 v1.0.4, each pinned by
# S3 key, versionId, byte size and MD5 (= single-part ETag) in selection.tsv.
# The two 16-bit re-exported recordings (decision != keep) are never fetched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="openneuro_ds002778_biosemi_rest_eeg_counts_i32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE_URL="https://s3.amazonaws.com/openneuro.org"
TOOL="$RECIPE_DIR/scripts/biosemi_bdf.py"
SELECTION="$RECIPE_DIR/selection.tsv"
UA="openzl-public-datasets-ds002778/1.0"
DESCRIPTION_KEY="ds002778/dataset_description.json"
DESCRIPTION_VERSION="Wup0bJJGT29TKG.1BaQLCO_ACweq47lB"
DESCRIPTION_MD5="9c11d5aebc29faeedab9240a43e66ccc"
EXPECTED_FILES=44
EXPECTED_BYTES=541310976

mkdir -p "$DOWNLOAD_DIR/bdf" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

CURL_SMALL=(curl --fail --silent --show-error --location --retry 5 --retry-delay 5
  --retry-all-errors --max-time 120 --user-agent "$UA")
CURL_BULK=(curl --fail --silent --show-error --location --retry 10 --retry-delay 5
  --retry-all-errors --speed-limit 1024 --speed-time 120 --user-agent "$UA")

python3 -I "$TOOL" selftest

# 1. License evidence: pinned object version of dataset_description.json.
description="$DOWNLOAD_DIR/dataset_description.json"
if [[ ! -f "$description" || "$(md5sum "$description" | awk '{print $1}')" != "$DESCRIPTION_MD5" ]]; then
  "${CURL_SMALL[@]}" --max-filesize 100000 --output "$description.part" \
    "$BASE_URL/$DESCRIPTION_KEY?versionId=$DESCRIPTION_VERSION"
  if [[ "$(md5sum "$description.part" | awk '{print $1}')" != "$DESCRIPTION_MD5" ]]; then
    echo "dataset_description.json MD5 mismatch" >&2
    rm -f "$description.part"
    exit 1
  fi
  mv "$description.part" "$description"
fi
python3 -I "$TOOL" check-description --path "$description"

# 2. The 44 kept BDF recordings (resumable; size, MD5 and strict BDF layout
#    are checked before a file is accepted).
files=0
bytes=0
while IFS=$'\t' read -r subject session key version_id size md5 nrec decision; do
  [[ "$subject" == "subject" || -z "$subject" ]] && continue
  [[ "$decision" == "keep" ]] || { echo "skip $subject $session ($decision)"; continue; }
  files=$((files + 1))
  bytes=$((bytes + size))
  target="$DOWNLOAD_DIR/bdf/${key##*/}"
  if [[ -f "$target" && "$(stat -c %s "$target")" == "$size" \
        && "$(md5sum "$target" | awk '{print $1}')" == "$md5" ]]; then
    echo "bdf ok (cached) ${key##*/}"
  else
    rm -f "$target"
    # A complete or oversized leftover .part cannot be resumed (HTTP 416).
    if [[ -f "$target.part" && "$(stat -c %s "$target.part")" -ge "$size" ]]; then
      rm -f "$target.part"
    fi
    "${CURL_BULK[@]}" -C - --max-filesize "$((size + 1))" --output "$target.part" \
      "$BASE_URL/$key?versionId=$version_id"
    if [[ "$(stat -c %s "$target.part")" != "$size" \
          || "$(md5sum "$target.part" | awk '{print $1}')" != "$md5" ]]; then
      echo "size/MD5 mismatch for ${key##*/}" >&2
      rm -f "$target.part"
      exit 1
    fi
    mv "$target.part" "$target"
    echo "bdf fetched ${key##*/} bytes=$size"
  fi
  python3 -I "$TOOL" check-bdf --path "$target" --nrec "$nrec"
done < "$SELECTION"

if [[ "$files" -ne "$EXPECTED_FILES" || "$bytes" -ne "$EXPECTED_BYTES" ]]; then
  echo "expected $EXPECTED_FILES files / $EXPECTED_BYTES bytes, selection gave $files / $bytes" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$files bytes=$bytes"
