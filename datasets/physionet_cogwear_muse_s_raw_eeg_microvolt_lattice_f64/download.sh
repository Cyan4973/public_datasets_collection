#!/usr/bin/env bash
# Fetch the pinned PhysioNet CogWear (consumer-grade-wearables 1.0.0) release
# archive (one 187,856,113-byte zip on the official PhysioNet open-data S3
# mirror; the PhysioNet "get-zip" link redirects to the same object), then
# check its size, its central-directory SHA-256, the zip metadata of the 85
# muse_eeg.csv members, the SHA256SUMS/LICENSE/README members, and the SHA-256
# and header of every muse_eeg.csv member against the release SHA256SUMS.txt.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="physionet_cogwear_muse_s_raw_eeg_microvolt_lattice_f64"
ZIP_NAME="consumer-grade-wearables-1.0.0.zip"
ZIP_SIZE=187856113
ZIP_URL="${COGWEAR_ZIP_URL:-https://physionet-open.s3.amazonaws.com/consumer-grade-wearables/$ZIP_NAME}"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-cogwear-muse/1.0"
HELPER="$RECIPE_DIR/scripts/cogwear_muse.py"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID url=$ZIP_URL"

python3 -I "$HELPER" selftest

OUT="$DOWNLOAD_DIR/$ZIP_NAME"
size_of() { stat -c %s "$1" 2>/dev/null || echo 0; }

if [ -f "$OUT" ] && [ "$(size_of "$OUT")" = "$ZIP_SIZE" ]; then
  echo "cache_hit file=$ZIP_NAME"
else
  rm -f "$OUT"
  PART="$OUT.part"
  if [ -f "$PART" ] && [ "$(size_of "$PART")" -gt "$ZIP_SIZE" ]; then
    echo "discarding oversized partial file"
    rm -f "$PART"
  fi
  # Liveness check: one-byte range GET must return the pinned total size.
  range_hdr="$(curl --fail --silent --show-error --location --range 0-0 --connect-timeout 30 \
    --max-time 120 --user-agent "$UA" --output /dev/null --dump-header - "$ZIP_URL" | tr -d '\r')"
  echo "$range_hdr" | grep -qi "^content-range: bytes 0-0/$ZIP_SIZE\$" || {
    echo "FATAL: archive no longer reports size $ZIP_SIZE (release changed or URL moved)" >&2
    exit 1
  }
  for attempt in 1 2 3 4 5 6; do
    rc=0
    curl --fail --silent --show-error --location -C - \
      --retry 10 --retry-delay 5 --retry-all-errors --connect-timeout 30 \
      --speed-limit 1024 --speed-time 120 --max-filesize 200000000 \
      --user-agent "$UA" --output "$PART" "$ZIP_URL" || rc=$?
    got="$(size_of "$PART")"
    echo "[$(date -Is)] attempt=$attempt curl_exit=$rc bytes=$got"
    if [ "$got" = "$ZIP_SIZE" ]; then
      break
    fi
    if [ "$got" -gt "$ZIP_SIZE" ]; then
      rm -f "$PART"
    fi
    sleep 10
  done
  if [ "$(size_of "$PART")" != "$ZIP_SIZE" ]; then
    echo "FATAL: archive incomplete after retries ($(size_of "$PART") of $ZIP_SIZE bytes); re-run to resume" >&2
    exit 1
  fi
  mv "$PART" "$OUT"
fi

if ! python3 -I "$HELPER" check-download --zip "$OUT" --marker "$DOWNLOAD_DIR/download_check.json"; then
  echo "FATAL: archive failed semantic validation; removing it so the next run refetches" >&2
  rm -f "$OUT"
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
