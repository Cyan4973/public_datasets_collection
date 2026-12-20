#!/usr/bin/env bash
# Fetch the pinned PhysioNet CogWear (consumer-grade-wearables 1.0.0) Samsung
# Galaxy Watch4 PPG files: the 86 samsung_bvp.csv files whose header is
# 'PPG GREEN,time' (the 6 pilot files headed 'Samsung HR Raw Sensor,time' are
# listed in the table but not fetched), plus SHA256SUMS.txt, LICENSE.txt and
# README.md. Every file is checked against the pinned table and the release
# SHA256SUMS.txt, then each CSV is validated semantically.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="physionet_cogwear_galaxy_watch4_ppg_green_raw_u32"
VERSION="1.0.0"
BASE_URL="${COGWEAR_BASE_URL:-https://physionet-open.s3.amazonaws.com/consumer-grade-wearables/$VERSION}"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-cogwear-ppg/1.0"
MAX_PASSES="${COGWEAR_MAX_PASSES:-6}"
HELPER="$RECIPE_DIR/scripts/cogwear_ppg.py"

SUMS_SHA256="9d1911dae8740be98608179ff45a30ca604f74b3712d8aa63bde3a35dc2a9510"
LICENSE_SHA256="bcdfcd4f31c790e30fb645dc36414907172405897adff329ad379eed85d12017"
README_SHA256="54f98b6b9a6063d3ac9b6dfff298d5fd96e7609d18a23159dfacd184acab24d5"

mkdir -p "$DOWNLOAD_DIR/files" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID version=$VERSION base=$BASE_URL"

python3 -I "$HELPER" selftest

fetch_small() {
  local name="$1" expected="$2" max_bytes="$3"
  local out="$DOWNLOAD_DIR/$name"
  if [ -s "$out" ] && printf '%s  %s\n' "$expected" "$out" | sha256sum --check --status; then
    echo "cache_hit file=$name"
    return
  fi
  rm -f "$out" "$out.part"
  echo "fetch file=$name"
  curl --fail --silent --show-error --location \
    --retry 10 --retry-delay 5 --retry-all-errors --connect-timeout 30 \
    --speed-limit 1024 --speed-time 120 --max-filesize "$max_bytes" \
    --user-agent "$UA" --output "$out.part" "$BASE_URL/$name"
  if ! printf '%s  %s\n' "$expected" "$out.part" | sha256sum --check --status; then
    echo "FATAL: sha256 mismatch for $name (release changed or transfer corrupted)" >&2
    rm -f "$out.part"
    exit 1
  fi
  mv "$out.part" "$out"
}

fetch_small "SHA256SUMS.txt" "$SUMS_SHA256" 1000000
fetch_small "LICENSE.txt" "$LICENSE_SHA256" 200000
fetch_small "README.md" "$README_SHA256" 100000

grep -qx "$LICENSE_SHA256 LICENSE.txt" "$DOWNLOAD_DIR/SHA256SUMS.txt" || { echo "FATAL: SHA256SUMS.txt does not list the pinned LICENSE.txt" >&2; exit 1; }
grep -qx "$README_SHA256 README.md" "$DOWNLOAD_DIR/SHA256SUMS.txt" || { echo "FATAL: SHA256SUMS.txt does not list the pinned README.md" >&2; exit 1; }
head -n 1 "$DOWNLOAD_DIR/LICENSE.txt" | grep -q "^## ODC Open Database License (ODbL)" || { echo "FATAL: LICENSE.txt is not the ODbL text" >&2; exit 1; }
grep -q "samsung_bvp.csv - PPG Green signal from Samsung Galaxy Watch4" "$DOWNLOAD_DIR/README.md" || { echo "FATAL: README.md no longer describes samsung_bvp.csv as Galaxy Watch4 PPG Green" >&2; exit 1; }
echo "release_files_ok license=ODbL-1.0"

# 86 small objects (8.9-280 KB): each pass promotes verified .part files,
# deletes corrupt ones and fetches what is still missing in one parallel curl
# run. Stalls are caught by --speed-limit/--speed-time, not --max-time.
PARALLEL_FLAGS=()
if curl --help all 2>/dev/null | grep -q -- "--parallel-max"; then
  PARALLEL_FLAGS=(--parallel --parallel-max 8)
fi
CFG="$DOWNLOAD_DIR/.curl_batch.cfg"
PENDING_FILE="$DOWNLOAD_DIR/.pending_count"
pass=0
while :; do
  python3 -I "$HELPER" plan --download-dir "$DOWNLOAD_DIR" --base-url "$BASE_URL" \
    --config "$CFG" --pending-out "$PENDING_FILE"
  pending="$(cat "$PENDING_FILE")"
  if [ "$pending" = "0" ]; then
    break
  fi
  pass=$((pass + 1))
  if [ "$pass" -gt "$MAX_PASSES" ]; then
    echo "FATAL: $pending files still missing or invalid after $MAX_PASSES passes" >&2
    exit 1
  fi
  echo "[$(date -Is)] fetch pass=$pass files=$pending"
  rc=0
  curl ${PARALLEL_FLAGS[@]+"${PARALLEL_FLAGS[@]}"} --fail --silent --show-error --location \
    --retry 10 --retry-delay 5 --retry-all-errors --connect-timeout 30 \
    --speed-limit 1024 --speed-time 120 --max-filesize 1000000 \
    --user-agent "$UA" --config "$CFG" || rc=$?
  echo "[$(date -Is)] fetch pass=$pass curl_exit=$rc"
done
rm -f "$CFG" "$PENDING_FILE"

python3 -I "$HELPER" check-downloads --download-dir "$DOWNLOAD_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
