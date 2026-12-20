#!/usr/bin/env bash
# Fetch the pinned PhysioNet SensSmartTech 1.0.0 ECG CSV files (all 338
# CSV/*_ecg.csv, the original 500 Hz acquisitions; never the 1 kHz resampled
# WFDB/ copies) from the PhysioNet open-data S3 mirror, check each against the
# pinned table and the release SHA256SUMS.txt, then validate CSV semantics
# (exact header, integer signed-24-bit lead codes, increasing time axis with at
# most 16 corrupt non-advancing stamps per file, counted and reported).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="physionet_senssmarttech_ads1298_raw_ecg_lead2_counts_i32"
VERSION="1.0.0"
BASE_URL="${SENSSMARTTECH_BASE_URL:-https://physionet-open.s3.amazonaws.com/senssmarttech/$VERSION}"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-senssmarttech-ecg/1.0"
MAX_PASSES="${SENSSMARTTECH_MAX_PASSES:-6}"
HELPER="$RECIPE_DIR/scripts/senssmarttech_ecg.py"

# Pinned identities of the release-level files served for 1.0.0.
SUMS_SHA256="8af809d95f8100de78e8231664baa37105363d2fac52c2e75196c09145b399d6"
LICENSE_SHA256="9a78e7f22742dde9f66ae235ec793ba2212019dc4d0ced75c4da09ced0b35fb2"
README_SHA256="0ca4925f6d387919be870e25fde0b7cfa2c76dadfba60354800a2fd3d7c6a4c4"

mkdir -p "$DOWNLOAD_DIR/CSV" "$LOG_DIR"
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

fetch_small "SHA256SUMS.txt" "$SUMS_SHA256" 2000000
fetch_small "LICENSE.txt" "$LICENSE_SHA256" 200000
fetch_small "README.txt" "$README_SHA256" 100000

grep -qx "$LICENSE_SHA256 LICENSE.txt" "$DOWNLOAD_DIR/SHA256SUMS.txt" || { echo "FATAL: SHA256SUMS.txt does not list the pinned LICENSE.txt" >&2; exit 1; }
grep -qx "$README_SHA256 README.txt" "$DOWNLOAD_DIR/SHA256SUMS.txt" || { echo "FATAL: SHA256SUMS.txt does not list the pinned README.txt" >&2; exit 1; }
head -n 1 "$DOWNLOAD_DIR/LICENSE.txt" | grep -q "^Creative Commons Attribution 4.0 International Public License" || { echo "FATAL: LICENSE.txt is not the CC BY 4.0 legal code" >&2; exit 1; }
grep -q "CSV files contain original sensor acquisition times" "$DOWNLOAD_DIR/README.txt" || { echo "FATAL: README.txt no longer describes CSV as original acquisitions" >&2; exit 1; }
echo "release_files_ok license=CC-BY-4.0"

# 338 small objects (450-610 KB each): each pass promotes verified .part
# files, deletes corrupt ones, and fetches what is still missing in one
# parallel curl run. No per-file --max-time; stalls are caught by
# --speed-limit/--speed-time.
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
