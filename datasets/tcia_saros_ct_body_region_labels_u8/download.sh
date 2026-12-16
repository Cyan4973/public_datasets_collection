#!/usr/bin/env bash
# Download the pinned SAROS v2 segmentation archive, its Segmentation-Info
# spreadsheet and the TCIA landing page (license evidence).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="tcia_saros_ct_body_region_labels_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-saros/1.0"

# TCIA wp-content URLs can move when the site is restructured; the archive is
# pinned by size, ETag (advisory), the SHA-256 of its central directory + EOCD,
# and per-member CRC-32 checks.
LANDING_URL="https://www.cancerimagingarchive.net/analysis-result/saros/"
ZIP_URL="https://www.cancerimagingarchive.net/wp-content/uploads/SAROS-Collection-NIfTI-files-v2_03-70-2024.zip"
CSV_URL="https://www.cancerimagingarchive.net/wp-content/uploads/Segmentation-Info_09-29-2023.csv"
ZIP_NAME="SAROS-Collection-NIfTI-files-v2_03-70-2024.zip"
CSV_NAME="Segmentation-Info_09-29-2023.csv"
EXPECTED_ZIP_BYTES=91193563
EXPECTED_ZIP_ETAG='"56f80db-613198b0c1a73"'
EXPECTED_ZIP_SHA256="b509ff70fa69673b0697dac711a92b0e04476780feadf089927a7c8fcd7037e5"   # pinned from the first driver download (2026-12-16)
CD_OFFSET=90425173       # central directory start (768,368 bytes) + 22-byte EOCD
EXPECTED_CD_SHA256="2a5af29f7a2ca8a34bb85899a109863ab2a7740e7faddd64bdc29485504ffa0a"
EXPECTED_CSV_BYTES=180787
EXPECTED_CSV_SHA256="66d932459fbb9c294fcd1322ae55b7609d302909d342658de4f641acfe96a92e"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# 1. landing page: license evidence
landing="$DOWNLOAD_DIR/saros_landing.html"
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
  --max-time 120 --max-filesize 5000000 --user-agent "$UA" -o "$landing.part" "$LANDING_URL"
mv "$landing.part" "$landing"
for needle in "CC BY 4.0" "creativecommons.org/licenses/by/4.0" "10.25737/SZ96-ZG60" "$ZIP_NAME"; do
  if ! grep -qF "$needle" "$landing"; then
    echo "FATAL: landing page lacks expected text: $needle" >&2
    exit 1
  fi
done
echo "landing_ok license=CC-BY-4.0 doi=10.25737/SZ96-ZG60 v2_zip_linked=1"

# 2. Segmentation-Info spreadsheet (per-case metadata)
csv="$DOWNLOAD_DIR/$CSV_NAME"
if [ ! -s "$csv" ] || ! printf '%s  %s\n' "$EXPECTED_CSV_SHA256" "$csv" | sha256sum --check --status; then
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 120 --max-filesize 1000000 --user-agent "$UA" -o "$csv.part" "$CSV_URL"
  mv "$csv.part" "$csv"
fi
[ "$(wc -c < "$csv" | tr -d ' ')" = "$EXPECTED_CSV_BYTES" ] || { echo "FATAL: CSV size mismatch" >&2; exit 1; }
printf '%s  %s\n' "$EXPECTED_CSV_SHA256" "$csv" | sha256sum --check --status || { echo "FATAL: CSV sha256 mismatch" >&2; exit 1; }
head -1 "$csv" | grep -q '^id,.*tcia_collection,.*anatomic_region' || { echo "FATAL: CSV header unexpected" >&2; exit 1; }
echo "csv_ok bytes=$EXPECTED_CSV_BYTES"

# 3. the v2 NIfTI archive (~91 MB): whole file, resumable, stall-bounded
archive="$DOWNLOAD_DIR/$ZIP_NAME"
etag="$(curl --silent --show-error --location --head --max-time 60 --user-agent "$UA" "$ZIP_URL" \
  | tr -d '\r' | awk 'tolower($1)=="etag:"{print $2}' | tail -1 || true)"
if [ "$etag" != "$EXPECTED_ZIP_ETAG" ]; then
  echo "WARNING: ETag now '$etag' (pinned $EXPECTED_ZIP_ETAG); relying on size + central-directory hash"
fi
if [ -s "$archive" ] && [ "$(wc -c < "$archive" | tr -d ' ')" = "$EXPECTED_ZIP_BYTES" ]; then
  echo "cache_hit path=$archive"
else
  echo "downloading url=$ZIP_URL expected_bytes=$EXPECTED_ZIP_BYTES"
  curl --fail --location --continue-at - \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 \
    --user-agent "$UA" -o "$archive.part" "$ZIP_URL"
  mv "$archive.part" "$archive"
fi
actual="$(wc -c < "$archive" | tr -d ' ')"
if [ "$actual" != "$EXPECTED_ZIP_BYTES" ]; then
  echo "FATAL: archive size $actual != $EXPECTED_ZIP_BYTES" >&2
  rm -f "$archive"
  exit 1
fi
cd_sha="$(tail -c +"$((CD_OFFSET + 1))" "$archive" | sha256sum | cut -d' ' -f1)"
if [ "$cd_sha" != "$EXPECTED_CD_SHA256" ]; then
  echo "FATAL: central directory sha256 $cd_sha != $EXPECTED_CD_SHA256 (archive changed or corrupt)" >&2
  exit 1
fi
zip_sha="$(sha256sum "$archive" | cut -d' ' -f1)"
echo "archive_sha256=$zip_sha"
if [ -n "$EXPECTED_ZIP_SHA256" ] && [ "$zip_sha" != "$EXPECTED_ZIP_SHA256" ]; then
  echo "FATAL: archive sha256 mismatch" >&2
  exit 1
fi
# semantic check: 900 body-regions volumes, CRC-32 of each, NIfTI-1 header,
# datatype 2/512, unscaled, labels within {0..13,255}
python3 -I "$RECIPE_DIR/scripts/saros.py" check-zip --zip "$archive"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
