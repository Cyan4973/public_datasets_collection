#!/usr/bin/env bash
# Download the OpenIPF weekly bulk CSV zip (public domain) and validate it.
#
# OpenPowerlifting publishes only a rolling weekly "latest" file (no dated
# archive), so the recipe pins the snapshot identity (CSV member name, zip
# size, CSV size and CRC-32) and fails cleanly on drift; the zip SHA-256 is
# recorded in snapshot.json and re-checked by build.sh and verify.sh.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="openipf_powerlifting_attempt_kg_f16"
ZIP_URL="https://openpowerlifting.gitlab.io/opl-csv/files/openipf-latest.zip"
PRINT_URL="https://openpowerlifting.gitlab.io/opl-csv/print.html"

# Pinned snapshot (probed 2026-12-22: HEAD content-length 69098610,
# last-modified Sat, 19 Dec 2026 03:05:34 GMT; local zip header of the CSV member).
EXPECTED_SNAPSHOT="openipf-2026-12-19-ff7206c5"
EXPECTED_ZIP_BYTES=69098610
EXPECTED_CSV_BYTES=334619081
EXPECTED_CSV_CRC="0dd300d9"

DOWNLOAD_DIR="$REPO_ROOT/$DATA_DIR/downloads/$DATASET_ID"
LOG_DIR="$REPO_ROOT/$DATA_DIR/logs/$DATASET_ID"
UA="openzl-public-datasets-openipf/1.0"
mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID url=$ZIP_URL pinned_snapshot=$EXPECTED_SNAPSHOT"

ZIP="$DOWNLOAD_DIR/openipf-latest.zip"
PRINT="$DOWNLOAD_DIR/opl-csv-print.html"
SNAP="$DOWNLOAD_DIR/snapshot.json"

# License / documentation page (small).
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
  --max-time 120 --max-filesize 5000000 --user-agent "$UA" --output "$PRINT.part" "$PRINT_URL"
mv "$PRINT.part" "$PRINT"

# Response headers for provenance (small HEAD request).
HEADERS="$(curl --fail --silent --show-error --location --head --max-time 60 --user-agent "$UA" "$ZIP_URL" | tr -d '\r')"
LAST_MODIFIED="$(printf '%s\n' "$HEADERS" | awk -F': ' 'tolower($1)=="last-modified"{v=$2} END{print v}')"
ETAG="$(printf '%s\n' "$HEADERS" | awk -F': ' 'tolower($1)=="etag"{v=$2} END{gsub(/"/,"",v); print v}')"
REMOTE_BYTES="$(printf '%s\n' "$HEADERS" | awk -F': ' 'tolower($1)=="content-length"{v=$2} END{print v}')"
echo "remote last_modified=$LAST_MODIFIED etag=$ETAG content_length=$REMOTE_BYTES"

if [ -s "$ZIP" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
  echo "cache_hit path=$ZIP bytes=$(wc -c < "$ZIP" | tr -d ' ')"
else
  if [ -n "$REMOTE_BYTES" ] && [ "$REMOTE_BYTES" != "$EXPECTED_ZIP_BYTES" ] && [ "${OPENIPF_ALLOW_DRIFT:-0}" != "1" ]; then
    echo "FATAL: upstream snapshot drift before download: content-length $REMOTE_BYTES != pinned $EXPECTED_ZIP_BYTES ($EXPECTED_SNAPSHOT)." >&2
    echo "FATAL: openipf-latest.zip is replaced weekly and no dated archive exists; re-pin EXPECTED_* in download.sh (and the manifest counts after rebuilding) or rerun with OPENIPF_ALLOW_DRIFT=1." >&2
    exit 1
  fi
  rm -f "$ZIP"
  # The host ignores Range requests (HTTP 200 instead of 206), so a resume
  # attempt fails with curl exit 33; then restart the ~69 MB transfer from zero.
  ok=0
  for attempt in 1 2 3 4; do
    set +e
    curl --fail --location --continue-at - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" --output "$ZIP.part" "$ZIP_URL"
    rc=$?
    set -e
    if [ "$rc" -eq 0 ]; then ok=1; break; fi
    echo "curl attempt=$attempt exit=$rc; discarding partial file and restarting (host does not honour Range)" >&2
    rm -f "$ZIP.part"
    sleep 10
  done
  if [ "$ok" != "1" ]; then
    echo "FATAL: download failed after retries" >&2
    exit 1
  fi
  mv "$ZIP.part" "$ZIP"
fi

ALLOW=()
if [ "${OPENIPF_ALLOW_DRIFT:-0}" = "1" ]; then ALLOW=(--allow-drift); fi
python3 -I "$RECIPE_DIR/scripts/validate_download.py" \
  --zip "$ZIP" --print-html "$PRINT" --snapshot-json "$SNAP" \
  --expected-snapshot "$EXPECTED_SNAPSHOT" --expected-zip-bytes "$EXPECTED_ZIP_BYTES" \
  --expected-csv-bytes "$EXPECTED_CSV_BYTES" --expected-csv-crc "$EXPECTED_CSV_CRC" \
  --source-url "$ZIP_URL" --http-last-modified "$LAST_MODIFIED" --http-etag "$ETAG" \
  "${ALLOW[@]}"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
