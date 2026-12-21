#!/usr/bin/env bash
# Acquire the CC0 dataset description and the ten pinned eegfmriNF BrainVision
# runs (vhdr + vmrk + multiplexed INT_16 .eeg; 2,823,721,588 B in total) of
# OpenNeuro ds002336 (XP1). BrainVision MULTIPLEXED data interleave all 64
# channels per sample point, so a whole-run channel stream needs the whole
# .eeg file. Every object is fetched at its pinned S3 versionId and checked
# for size, MD5 (= single-part ETag) and BrainVision semantics.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="openneuro_ds002336_xp1_inscanner_eeg_tr_epoch_i16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE_URL="https://s3.amazonaws.com/openneuro.org"
TOOL="$RECIPE_DIR/scripts/bv_eeg.py"
SELECTION="$RECIPE_DIR/selection.tsv"
UA="openzl-public-datasets-ds002336-eeg/1.0"
DESCRIPTION_KEY="ds002336/dataset_description.json"
DESCRIPTION_VERSION="D4m1Tum19iM30PtuiZ9_qeLop5AA.NKI"
DESCRIPTION_MD5="072eebdd2f648f76d58db821da0568fa"
EXPECTED_RUNS=10

mkdir -p "$DOWNLOAD_DIR/eeg" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

CURL_SMALL=(curl --fail --silent --show-error --location --retry 5 --retry-delay 5
  --retry-all-errors --max-time 120 --user-agent "$UA")
# curl's own --retry restarts from where that invocation began, so keep it
# small; the outer attempt loop always resumes from the current .part size.
CURL_BULK=(curl --fail --silent --show-error --location --retry 3 --retry-delay 5
  --retry-all-errors --speed-limit 1024 --speed-time 120 --user-agent "$UA")

md5_of() { md5sum "$1" | awk '{print $1}'; }
size_of() { stat -c %s "$1"; }

python3 -I "$TOOL" selftest

# Small pinned object: fetch into .part, require size and MD5, then rename.
fetch_small() {
  local key="$1" version="$2" size="$3" md5="$4" target="$5"
  if [[ -f "$target" && "$(size_of "$target")" == "$size" && "$(md5_of "$target")" == "$md5" ]]; then
    return 0
  fi
  rm -f "$target" "$target.part"
  "${CURL_SMALL[@]}" --max-filesize 1000000 --output "$target.part" "$BASE_URL/$key?versionId=$version" < /dev/null
  if [[ "$(size_of "$target.part")" != "$size" || "$(md5_of "$target.part")" != "$md5" ]]; then
    echo "size/MD5 mismatch for $key" >&2
    rm -f "$target.part"
    exit 1
  fi
  mv "$target.part" "$target"
}

# 1. License evidence.
description="$DOWNLOAD_DIR/dataset_description.json"
fetch_small "$DESCRIPTION_KEY" "$DESCRIPTION_VERSION" 1696 "$DESCRIPTION_MD5" "$description"
python3 -I "$TOOL" check-description --path "$description"

# 2. Per run: header + markers first (cheap semantic gate), then the .eeg.
runs=0
while IFS=$'\t' read -r subject task eeg_version eeg_size eeg_md5 vhdr_version vhdr_size vhdr_md5 \
    vmrk_version vmrk_size vmrk_md5 n_frames r128_count first_r128 last_r128; do
  [[ "$subject" == "subject" || -z "$subject" ]] && continue
  runs=$((runs + 1))
  base="${subject}_task-${task}_eeg"
  prefix="ds002336/$subject/eeg/$base"
  fetch_small "$prefix.vhdr" "$vhdr_version" "$vhdr_size" "$vhdr_md5" "$DOWNLOAD_DIR/eeg/$base.vhdr"
  fetch_small "$prefix.vmrk" "$vmrk_version" "$vmrk_size" "$vmrk_md5" "$DOWNLOAD_DIR/eeg/$base.vmrk"
  python3 -I "$TOOL" check-run --selection "$SELECTION" --subject "$subject" --dir "$DOWNLOAD_DIR/eeg" < /dev/null

  target="$DOWNLOAD_DIR/eeg/$base.eeg"
  url="$BASE_URL/$prefix.eeg?versionId=$eeg_version"
  if [[ -f "$target" ]]; then
    if [[ "$(size_of "$target")" == "$eeg_size" && "$(md5_of "$target")" == "$eeg_md5" ]]; then
      echo "eeg ok (cached) $subject"
      continue
    fi
    echo "cached $target fails size/MD5; refetching" >&2
    rm -f "$target"
  fi
  # A complete-but-wrong or oversized leftover .part cannot be resumed.
  if [[ -f "$target.part" ]]; then
    part_size="$(size_of "$target.part")"
    if [[ "$part_size" -gt "$eeg_size" ]] || { [[ "$part_size" -eq "$eeg_size" ]] && [[ "$(md5_of "$target.part")" != "$eeg_md5" ]]; }; then
      echo "discarding unusable partial $target.part ($part_size B)" >&2
      rm -f "$target.part"
    fi
  fi
  for attempt in 1 2 3 4 5 6 7 8 9 10 11 12; do
    have=0
    [[ -f "$target.part" ]] && have="$(size_of "$target.part")"
    [[ "$have" -eq "$eeg_size" ]] && break
    echo "[$(date -Is)] fetching $subject eeg from byte $have of $eeg_size (attempt $attempt)"
    "${CURL_BULK[@]}" -C - --max-filesize "$eeg_size" --output "$target.part" "$url" < /dev/null \
      || echo "curl exited $? for $subject (attempt $attempt)" >&2
    if [[ -f "$target.part" && "$(size_of "$target.part")" -gt "$eeg_size" ]]; then
      echo "partial grew beyond pinned size; restarting $subject" >&2
      rm -f "$target.part"
    fi
    [[ -f "$target.part" && "$(size_of "$target.part")" -eq "$eeg_size" ]] && break
    sleep $((attempt * 15))
  done
  if [[ ! -f "$target.part" || "$(size_of "$target.part")" != "$eeg_size" ]]; then
    echo "could not fetch $subject eeg to the pinned size $eeg_size" >&2
    exit 1
  fi
  if [[ "$(md5_of "$target.part")" != "$eeg_md5" ]]; then
    echo "MD5 mismatch for $subject eeg; removing partial file" >&2
    rm -f "$target.part"
    exit 1
  fi
  # Semantic check: frame count, selected channels non-constant at start/middle/end.
  python3 -I "$TOOL" check-run --selection "$SELECTION" --subject "$subject" --dir "$DOWNLOAD_DIR/eeg" \
    --eeg "$target.part" < /dev/null
  mv "$target.part" "$target"
  echo "[$(date -Is)] eeg fetched $subject bytes=$eeg_size"
done < "$SELECTION"

if [[ "$runs" -ne "$EXPECTED_RUNS" ]]; then
  echo "expected $EXPECTED_RUNS runs in selection.tsv, found $runs" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID runs=$runs"
