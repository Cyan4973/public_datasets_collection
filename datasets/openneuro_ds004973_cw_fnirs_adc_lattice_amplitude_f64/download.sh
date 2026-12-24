#!/usr/bin/env bash
# Fetch the 62 complete task 1-4 SNIRF files of OpenNeuro ds004973 1.0.1 (pinned
# by size and S3 single-part MD5 ETag in runs.tsv), their BIDS channels.tsv /
# nirs.json sidecars, the license/snapshot metadata and the paginated S3
# listing. The 14 truncated task 1-4 objects (excluded_truncated.tsv) and
# tasks 5-12 are never fetched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="openneuro_ds004973_cw_fnirs_adc_lattice_amplitude_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BUCKET="https://s3.amazonaws.com/openneuro.org"
USER_AGENT="openzl-public-datasets-openneuro-ds004973-fnirs/1.0"
MAX_LISTING_PAGES=20

mkdir -p "$DOWNLOAD_DIR/metadata" "$DOWNLOAD_DIR/sidecars" "$DOWNLOAD_DIR/runs" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

export PYTHONDONTWRITEBYTECODE=1
TOOL=(python3 -I -B "$RECIPE_DIR/scripts/ds004973_fnirs.py")

die() {
  echo "ERROR: $*" >&2
  exit 1
}

# fetch_small URL OUTPUT MAX_BYTES: small metadata, always refreshed.
fetch_small() {
  local url="$1" output="$2" cap="$3"
  mkdir -p "$(dirname "$output")"
  rm -f "$output.part"
  curl --fail --silent --show-error --location \
    --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 300 --max-filesize "$cap" \
    --user-agent "$USER_AGENT" --output "$output.part" "$url" < /dev/null
  mv "$output.part" "$output"
}

# fetch_file URL OUTPUT SIZE MD5: resumable whole-object download, stall-bounded
# (never --max-time), accepted only if size, MD5 (= pinned ETag) and the HDF5
# superblock end-of-file address all match.
fetch_file() {
  local url="$1" output="$2" size="$3" md5="$4" attempt have
  if [ -f "$output" ] && "${TOOL[@]}" check-file "$output" "$size" "$md5" > /dev/null 2>&1; then
    echo "present file=${output##*/} bytes=$size"
    return 0
  fi
  rm -f "$output"
  for attempt in 1 2 3 4 5; do
    have=0
    [ -f "$output.part" ] && have="$(stat -c %s "$output.part")"
    if [ "$have" -gt "$size" ]; then
      rm -f "$output.part"
    fi
    if [ "$have" -lt "$size" ]; then
      set +e
      curl --fail --silent --show-error --location -C - \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
        --user-agent "$USER_AGENT" --output "$output.part" "$url" < /dev/null
      local status=$?
      set -e
      [ "$status" = 0 ] || { echo "curl_retry attempt=$attempt status=$status file=${output##*/}"; sleep 5; continue; }
    fi
    if "${TOOL[@]}" check-file "$output.part" "$size" "$md5"; then
      mv "$output.part" "$output"
      echo "fetched file=${output##*/} bytes=$size md5=$md5"
      return 0
    fi
    echo "invalid payload attempt=$attempt file=${output##*/}; restarting from zero"
    rm -f "$output.part"
  done
  die "could not fetch a valid copy of $url"
}

# 1. License and snapshot evidence (live bucket).
for name in dataset_description.json CHANGES README; do
  fetch_small "$BUCKET/ds004973/$name" "$DOWNLOAD_DIR/metadata/$name" 1000000
done

# 2. Full S3 listing of ds004973/ (paginated with the continuation token).
rm -f "$DOWNLOAD_DIR"/metadata/listing_*.xml
cont=""
page=0
while :; do
  url="$BUCKET?list-type=2&prefix=ds004973/&max-keys=1000"
  [ -z "$cont" ] || url="$url&continuation-token=$cont"
  out="$DOWNLOAD_DIR/metadata/listing_$(printf '%03d' "$page").xml"
  fetch_small "$url" "$out" 5000000
  cont="$("${TOOL[@]}" listing-next "$out")"
  page=$((page + 1))
  [ -n "$cont" ] || break
  [ "$page" -lt "$MAX_LISTING_PAGES" ] || die "S3 listing exceeded $MAX_LISTING_PAGES pages"
done
"${TOOL[@]}" check-metadata --download-dir "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"

# 3. Sidecars and SNIRF files of the 62 pinned runs.
count=0
while IFS=$'\t' read -r subject task key size md5; do
  [ "$subject" != "subject" ] || continue
  stem="${subject}_task-${task}"
  for suffix in channels.tsv nirs.json; do
    fetch_small "$BUCKET/ds004973/$subject/nirs/${stem}_$suffix" "$DOWNLOAD_DIR/sidecars/${stem}_$suffix" 200000
  done
  fetch_file "$BUCKET/$key" "$DOWNLOAD_DIR/runs/${stem}_nirs.snirf" "$size" "$md5"
  count=$((count + 1))
done < "$RECIPE_DIR/runs.tsv"
[ "$count" = 62 ] || die "expected 62 runs, processed $count"
"${TOOL[@]}" check-sidecars --download-dir "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID runs=$count bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
