#!/usr/bin/env bash
# Fetch the pinned PhysioNet Pulse Transit Time PPG 1.1.0 csv/ release: the 66
# subject-activity record CSVs (csv/s<N>_<sit|walk|run>.csv, about 40 MB each,
# 2,663,993,933 B total) plus SHA256SUMS.txt, RECORDS, README.txt and
# LICENSE.txt, from the anonymous PhysioNet open-data S3 mirror. Every file is
# checked against pinned SHA-256 values (scripts/csv_files.tsv, itself
# cross-checked against the release SHA256SUMS.txt and RECORDS). Not fetched:
# csv/subjects_info.csv (demographics), the WFDB .dat/.hea/.atr copies
# (12-bit requantized) and device_schematic.png.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="physionet_ptt_ppg_hx711_finger_loadcell_counts_i32"
VERSION="1.1.0"
BASE_URL="${PTT_PPG_BASE_URL:-https://physionet-open.s3.amazonaws.com/pulse-transit-time-ppg/$VERSION}"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-ptt-ppg-loadcell/1.0"
MAX_PASSES="${PTT_PPG_MAX_PASSES:-8}"
HELPER="$RECIPE_DIR/scripts/ptt_loadcell.py"

# Pinned identities of the release-level files served for 1.1.0.
SUMS_SHA256="02b3393e8aecc711a6ec56c19c1c3c9bb6ac0048691780f2c815318dd5c3a3de"
RECORDS_SHA256="0f142277c6ba294cb7af2318fa0671618b37e89df97e1a9cb41440ed595f3cf4"
LICENSE_SHA256="bcdfcd4f31c790e30fb645dc36414907172405897adff329ad379eed85d12017"
README_SHA256="6b1a0b8678fb7e9be5b9a01a254997dc3f68de6e3eaf52b877b774915673f4ee"

mkdir -p "$DOWNLOAD_DIR/csv" "$LOG_DIR"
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

fetch_small "SHA256SUMS.txt" "$SUMS_SHA256" 200000
fetch_small "RECORDS" "$RECORDS_SHA256" 10000
fetch_small "LICENSE.txt" "$LICENSE_SHA256" 200000
fetch_small "README.txt" "$README_SHA256" 100000

for pair in "$LICENSE_SHA256 LICENSE.txt" "$README_SHA256 README.txt" "$RECORDS_SHA256 RECORDS"; do
  grep -qx "$pair" "$DOWNLOAD_DIR/SHA256SUMS.txt" || { echo "FATAL: SHA256SUMS.txt does not list '$pair'" >&2; exit 1; }
done
head -n 1 "$DOWNLOAD_DIR/LICENSE.txt" | grep -q "^## ODC Open Database License (ODbL)" || { echo "FATAL: LICENSE.txt is not the ODbL text" >&2; exit 1; }
grep -q "^License: Open Data Commons Open Database License v1.0" "$DOWNLOAD_DIR/README.txt" || { echo "FATAL: README.txt license line changed" >&2; exit 1; }
grep -q "HX711 24-bit loadcell amplifier measuring" "$DOWNLOAD_DIR/README.txt" || { echo "FATAL: README.txt no longer documents the HX711 load cells" >&2; exit 1; }
echo "release_files_ok license=ODbL-1.0"

# 66 objects of 39-46 MB: each pass promotes verified .part files, deletes
# corrupt or oversize ones, and resumes what is still missing (continue-at -)
# in one parallel curl run. No --max-time; stalls are caught by
# --speed-limit/--speed-time and the next pass resumes the partial file.
PARALLEL_FLAGS=()
if curl --help all 2>/dev/null | grep -q -- "--parallel-max"; then
  PARALLEL_FLAGS=(--parallel --parallel-max 4)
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
    --speed-limit 1024 --speed-time 120 --max-filesize 60000000 \
    --user-agent "$UA" --config "$CFG" || rc=$?
  echo "[$(date -Is)] fetch pass=$pass curl_exit=$rc"
done
rm -f "$CFG" "$PENDING_FILE"

python3 -I "$HELPER" check-downloads --download-dir "$DOWNLOAD_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
