#!/usr/bin/env bash
# Fetch the 77 pinned NIST Bell-test (Shalm et al. 2015) find_sync time-tagger
# zips (sources.tsv) from the anonymous nist-belltestdata S3 bucket, plus the
# NIST Bell-test data page (license/disclaimer provenance).
#
# Resumable and stall-bounded (curl -C - with --speed-limit/--speed-time, no
# hard --max-time on payloads). Each zip lands in <name>.part and is renamed
# only after exact size, MD5 == pinned S3 ETag, single pinned member, CRC-32,
# 24-byte record framing and a valid trailing wall-clock marker all check out
# (scripts/validate_download.py).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nist_belltest_2015_timetagger_find_sync_timetags_u64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
VALIDATE="$RECIPE_DIR/scripts/validate_download.py"
BASE_URL="https://nist-belltestdata.s3.amazonaws.com"
PAGE_URL="https://www.nist.gov/pml/applied-physics-division/bell-test-research-software-and-data"
UA="openzl-public-datasets-nist-belltest/1.0"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$VALIDATE" inventory "$SOURCES"

# Liveness: one-byte range GET on the first pinned object.
first_key="$(awk -F'\t' 'NR==2 {print $5}' "$SOURCES")"
curl -fsSL --retry 5 --retry-delay 5 --max-time 60 -A "$UA" -r 0-0 -o /dev/null "$BASE_URL/$first_key"
echo "liveness=ok key=$first_key"

# Provenance: the NIST Bell-test data page carrying the belltestdata
# DISCLAIMER (use/copy/distribute/modify grant). Soft on fetch failure, fatal
# if a fetched page no longer carries the grant sentence.
page="$DOWNLOAD_DIR/nist_belltest_page.html"
if curl -fsSL --retry 3 --retry-delay 5 --max-time 120 -A "$UA" -o "$page.part" "$PAGE_URL"; then
  mv "$page.part" "$page"
  if ! sed -e 's/<[^>]*>//g' "$page" | tr -s ' \n\t' ' ' | grep -q "You may use, copy and distribute copies of the software and data in any medium"; then
    echo "FATAL: NIST Bell-test page no longer carries the belltestdata use/copy/distribute grant" >&2
    exit 1
  fi
  echo "license_page=ok sha256=$(sha256sum "$page" | awk '{print $1}')"
else
  rm -f "$page.part"
  echo "WARN: could not fetch NIST Bell-test page (provenance only)"
fi

fetched=0
cached=0
while IFS=$'\t' read -r station date run member key bytes md5 <&3; do
  [[ "$station" == "station" ]] && continue
  mkdir -p "$DOWNLOAD_DIR/$station/$date"
  target="$DOWNLOAD_DIR/$station/$date/$member.zip"
  if [[ -f "$target" && "${FORCE_DOWNLOAD:-0}" != "1" ]]; then
    if python3 -I "$VALIDATE" file "$SOURCES" "$key" "$target" >/dev/null; then
      cached=$((cached + 1))
      continue
    fi
    echo "cached $target failed validation; refetching"
  fi
  rm -f "$target"
  part="$target.part"
  if [[ -f "$part" ]] && (( $(stat -c %s "$part") > bytes )); then
    echo "discarding oversized partial $part"
    rm -f "$part"
  fi
  echo "fetch station=$station run=$date/$run bytes=$bytes key=$key"
  attempt=0
  until [[ -f "$part" && "$(stat -c %s "$part")" -eq "$bytes" ]] || curl -fL -C - --no-progress-meter --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --max-filesize $((bytes + 1)) \
      -A "$UA" -o "$part" "$BASE_URL/$key"; do
    attempt=$((attempt + 1))
    if (( attempt >= 3 )); then
      echo "FATAL: curl failed repeatedly for $key" >&2
      exit 1
    fi
    echo "retrying (resume) $key attempt=$attempt"
    sleep 10
  done
  if ! python3 -I "$VALIDATE" file "$SOURCES" "$key" "$part"; then
    echo "FATAL: downloaded payload failed validation; removing $part" >&2
    rm -f "$part"
    exit 1
  fi
  mv "$part" "$target"
  fetched=$((fetched + 1))
done 3< "$SOURCES"
echo "fetched=$fetched cached=$cached"

python3 -I "$VALIDATE" summary "$SOURCES" "$DOWNLOAD_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
