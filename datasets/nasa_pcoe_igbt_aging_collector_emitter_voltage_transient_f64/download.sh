#!/usr/bin/env bash
# Download the NASA PCoE IGBT Accelerated Aging archive (one pinned zip).
#
# data.nasa.gov answers the legacy URL with a 302 to a presigned S3 URL that
# expires after about an hour, and often returns 503. Every curl attempt
# therefore restarts from the data.nasa.gov URL (never a pinned S3 URL) and
# resumes the .part file with -C -.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_pcoe_igbt_aging_collector_emitter_voltage_transient_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

LANDING_URL="https://data.nasa.gov/dataset/insulated-gate-bipolar-transistor-igbt-accelerated-aging"
ZIP_URL="https://data.nasa.gov/docs/legacy/IGBTAgingData_04022009.zip"
ZIP_NAME="IGBTAgingData_04022009.zip"
ZIP_BYTES=240501751
# S3 ETag of the single-part object (= MD5), observed 2026-12-25, Last-Modified 2025-03-26.
ZIP_MD5="15738d57066f22be0e511a8aebafd15e"
# Filled in after the first full download (build phase); empty = log only.
ZIP_SHA256=""
UA="openzl-public-datasets-nasa-pcoe-igbt/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# 1) License / identity check on the official landing page (small HTML page).
landing="$DOWNLOAD_DIR/landing_page.html"
ok=0
for attempt in $(seq 1 15); do
  if curl -fsSL --max-time 90 --connect-timeout 30 --user-agent "$UA" \
      -o "$landing.part" "$LANDING_URL"; then
    mv "$landing.part" "$landing"; ok=1; break
  fi
  echo "landing page attempt $attempt failed; retrying"
  sleep 10
done
if [ "$ok" != 1 ]; then
  echo "FATAL: could not fetch landing page $LANDING_URL" >&2
  exit 1
fi
grep -q 'https://www.usa.gov/government-works' "$landing" || {
  echo "FATAL: landing page no longer declares license https://www.usa.gov/government-works" >&2; exit 1; }
grep -q 'docs/legacy/IGBTAgingData_04022009.zip' "$landing" || {
  echo "FATAL: landing page no longer lists $ZIP_NAME" >&2; exit 1; }
grep -q 'Prognostics Center of Excellence' "$landing" || {
  echo "FATAL: landing page does not identify the NASA PCoE dataset" >&2; exit 1; }
echo "license_check=ok license=https://www.usa.gov/government-works"

# 2) The archive, resumable.
zip_path="$DOWNLOAD_DIR/$ZIP_NAME"
part="$zip_path.part"
if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then rm -f "$zip_path" "$part"; fi
if [ -f "$zip_path" ] && [ "$(stat -c %s "$zip_path")" != "$ZIP_BYTES" ]; then
  echo "discarding wrong-sized cached archive"; rm -f "$zip_path"
fi
if [ ! -f "$zip_path" ]; then
  for attempt in $(seq 1 60); do
    have=0
    [ -f "$part" ] && have="$(stat -c %s "$part")"
    if [ "$have" -eq "$ZIP_BYTES" ]; then break; fi
    if [ "$have" -gt "$ZIP_BYTES" ]; then echo "oversized partial file; restarting"; rm -f "$part"; have=0; fi
    echo "[$(date -Is)] attempt $attempt: have $have / $ZIP_BYTES bytes"
    if ! curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 --connect-timeout 60 \
        --user-agent "$UA" -o "$part" "$ZIP_URL"; then
      echo "curl attempt $attempt ended with an error; will re-request a fresh redirect"
      sleep 15
    fi
  done
  have=0
  [ -f "$part" ] && have="$(stat -c %s "$part")"
  if [ "$have" -ne "$ZIP_BYTES" ]; then
    echo "FATAL: archive incomplete after retries ($have / $ZIP_BYTES bytes)" >&2
    exit 1
  fi
  head -c 4 "$part" | od -An -tx1 | grep -q '50 4b 03 04' || {
    echo "FATAL: payload is not a ZIP archive" >&2; rm -f "$part"; exit 1; }
  actual_md5="$(md5sum "$part" | cut -d' ' -f1)"
  if [ "$actual_md5" != "$ZIP_MD5" ]; then
    echo "FATAL: MD5 mismatch expected=$ZIP_MD5 actual=$actual_md5 (partial file discarded)" >&2
    rm -f "$part"
    exit 1
  fi
  mv "$part" "$zip_path"
else
  echo "cache_hit archive=$zip_path"
  actual_md5="$(md5sum "$zip_path" | cut -d' ' -f1)"
  if [ "$actual_md5" != "$ZIP_MD5" ]; then
    echo "FATAL: cached archive MD5 mismatch ($actual_md5); rerun with FORCE_DOWNLOAD=1" >&2
    exit 1
  fi
fi
echo "md5_check=ok md5=$ZIP_MD5 bytes=$ZIP_BYTES"
actual_sha256="$(sha256sum "$zip_path" | cut -d' ' -f1)"
echo "sha256=$actual_sha256"
if [ -n "$ZIP_SHA256" ] && [ "$actual_sha256" != "$ZIP_SHA256" ]; then
  echo "FATAL: SHA-256 mismatch expected=$ZIP_SHA256" >&2
  exit 1
fi

# 3) Semantic validation: pinned MAT members, inflated sizes and CRC32.
python3 -I -B "$RECIPE_DIR/scripts/igbt_transients.py" validate-zip --source "$zip_path"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
