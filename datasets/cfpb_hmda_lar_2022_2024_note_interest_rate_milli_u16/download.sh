#!/usr/bin/env bash
# Fetch the pinned FFIEC/CFPB HMDA 2022 and 2024 snapshot national public LAR
# zips and validate them semantically (single zip64 Deflate member with pinned
# name, uncompressed size and CRC-32 over the whole decompressed CSV, pinned
# 99-column header). The 2023 file is deliberately NOT fetched: it is the
# source of the accepted cfpb_hmda2023_lar_closing_costs_f64 recipe.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="cfpb_hmda_lar_2022_2024_note_interest_rate_milli_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
# No --user-agent override: the files.ffiec.cfpb.gov WAF answers 403 to custom
# and browser-like UAs (observed 2026-10-09) but serves curl's default UA.

# year  expected_bytes  expected_sha256 (pinned from the first full download, 2026-12-21)
RESOURCES=(
  "2022 877742261 ${EXPECTED_SHA256_2022:-df7ad5b544fe8dc7ca05de58a1975fd8970b829136f1538cea83882773e759d4}"
  "2024 664242987 ${EXPECTED_SHA256_2024:-9383890f38c2ae1ef46942e72e1a2a211aa0b979c0e46db5fd6d7eb8669f22c1}"
)

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

total=0
for spec in "${RESOURCES[@]}"; do
  read -r year expected_bytes expected_sha <<<"$spec"
  url="https://files.ffiec.cfpb.gov/static-data/snapshot/$year/${year}_public_lar_csv.zip"
  archive="$DOWNLOAD_DIR/${year}_public_lar_csv.zip"
  if [ -s "$archive" ] && [ "$(wc -c < "$archive" | tr -d ' ')" = "$expected_bytes" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    echo "cache_hit year=$year path=$archive"
  else
    if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then rm -f "$archive" "$archive.part"; fi
    if [ -s "$archive" ]; then mv "$archive" "$archive.part"; fi
    # Liveness: one-byte range GET.
    curl --fail --silent --show-error --location --max-time 60 --range 0-0 \
      --output /dev/null "$url"
    echo "downloading year=$year url=$url expected_bytes=$expected_bytes"
    curl --fail --location --continue-at - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --output "$archive.part" "$url"
    mv "$archive.part" "$archive"
  fi

  actual_bytes="$(wc -c < "$archive" | tr -d ' ')"
  if [ "$actual_bytes" != "$expected_bytes" ]; then
    echo "FATAL: $year zip size mismatch expected=$expected_bytes actual=$actual_bytes" >&2
    exit 1
  fi
  actual_sha="$(sha256sum "$archive" | cut -d' ' -f1)"
  echo "zip_sha256 year=$year sha256=$actual_sha"
  if [ -n "$expected_sha" ] && [ "$actual_sha" != "$expected_sha" ]; then
    echo "FATAL: $year zip SHA-256 mismatch expected=$expected_sha" >&2
    exit 1
  fi
  python3 -I "$RECIPE_DIR/scripts/hmda_rate.py" validate --year "$year" --archive "$archive"
  total=$((total + actual_bytes))
done

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$total"
