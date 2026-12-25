#!/usr/bin/env bash
# Download Mendeley Data p9bpx9ctcv version 5 (CADICA invasive coronary
# angiography dataset, Universidad de Malaga, CC BY 4.0): the dataset metadata
# record (licence evidence), the root file listing (sha256 of CADICA.zip) and
# the whole 3,072,373,423-byte bulk zip. The per-file public-files endpoint
# answers a Cloudflare 403 challenge to curl, so only the public-api bulk zip
# endpoint is used. It answers 302 to a presigned S3 URL valid for 300 s; every
# (resumed) attempt re-resolves the redirect. Nothing is extracted here: the
# inner CADICA.zip (3,076,112,179 bytes) is streamed by build.sh/verify.sh.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mendeley_cadica_siemens_artis_zee_coronary_angiography_cine_frames_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
export PYTHONDONTWRITEBYTECODE=1

META_URL="https://data.mendeley.com/public-api/datasets/p9bpx9ctcv?version=5"
FILES_URL="https://data.mendeley.com/public-api/datasets/p9bpx9ctcv/files?folder_id=root&version=5"
ZIP_URL="https://data.mendeley.com/public-api/zip/p9bpx9ctcv/download/5"
ZIP_SIZE=3072373423
MAX_TRIES="${MAX_TRIES:-40}"
UA="openzl-public-datasets-cadica/1.0"
CHECK="$RECIPE_DIR/scripts/cadica_download_check.py"
ZIP="$DOWNLOAD_DIR/p9bpx9ctcv-5.zip"

echo "[$(date -Is)] download start dataset=$DATASET_ID"
size_of() { stat -L -c %s "$1"; }

# 1. Dataset metadata (identity, DOI, licence) and root file listing. Small;
#    refetched every run.
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
  --max-time 120 --max-filesize 5000000 --user-agent "$UA" \
  --output "$DOWNLOAD_DIR/dataset_v5.json.part" "$META_URL"
mv "$DOWNLOAD_DIR/dataset_v5.json.part" "$DOWNLOAD_DIR/dataset_v5.json"
python3 -I -B "$CHECK" meta "$DOWNLOAD_DIR/dataset_v5.json"

curl --fail --silent --show-error --location --globoff --retry 5 --retry-delay 3 --retry-all-errors \
  --max-time 120 --max-filesize 5000000 --user-agent "$UA" \
  --output "$DOWNLOAD_DIR/files_root_v5.json.part" "$FILES_URL"
mv "$DOWNLOAD_DIR/files_root_v5.json.part" "$DOWNLOAD_DIR/files_root_v5.json"
python3 -I -B "$CHECK" files "$DOWNLOAD_DIR/files_root_v5.json"

# 2. Bulk zip, resumable into a .part file, validated before the rename.
if [ -f "$ZIP" ] && python3 -I -B "$CHECK" zip "$ZIP" --quick >/dev/null 2>&1; then
  echo "cache_hit file=$(basename "$ZIP") (structure ok; full check below)"
else
  part="$ZIP.part"
  [ -f "$ZIP" ] && mv "$ZIP" "$part"
  touch "$part"
  if [ "$(size_of "$part")" -gt "$ZIP_SIZE" ]; then
    echo "discarding oversized partial"; : > "$part"
  fi
  try=1
  while [ "$(size_of "$part")" -lt "$ZIP_SIZE" ]; do
    have="$(size_of "$part")"
    [ "$have" -gt 0 ] && echo "resuming at byte $have (attempt $try)"
    # --location re-resolves the 302 to a fresh presigned URL on every attempt;
    # stall detection via --speed-limit/--speed-time, no overall --max-time.
    if ! curl --fail --silent --show-error --location --globoff \
        --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
        --continue-at - --user-agent "$UA" --output "$part" "$ZIP_URL"; then
      echo "  attempt $try failed at bytes=$(size_of "$part")"
    fi
    if [ "$(size_of "$part")" -ge "$ZIP_SIZE" ]; then break; fi
    if [ "$try" -ge "$MAX_TRIES" ]; then
      echo "FATAL: giving up after $try attempts (re-run to resume)" >&2
      exit 1
    fi
    try=$((try + 1))
    sleep $(( try < 12 ? try * 5 : 60 ))
  done
  if ! python3 -I -B "$CHECK" zip "$part" --quick; then
    echo "FATAL: zip failed structural validation (size must be exactly $ZIP_SIZE); removing it" >&2
    rm -f "$part"
    exit 1
  fi
  mv "$part" "$ZIP"
fi

# 3. Full semantic check: inflate the single outer member (CRC32, size) and
#    match the sha256 of CADICA.zip published by the Mendeley files API.
if ! python3 -I -B "$CHECK" zip "$ZIP"; then
  echo "FATAL: zip content failed validation; removing it" >&2
  rm -f "$ZIP"
  exit 1
fi

echo "[$(date -Is)] download done dataset=$DATASET_ID zip_bytes=$(size_of "$ZIP")"
