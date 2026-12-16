#!/usr/bin/env bash
# Fetch PhysioNet "Tappy Keystroke Data" v1.0.0 Archived-Data.zip (keystroke
# logs only; Archived-users.zip with demographics/diagnosis is NOT fetched),
# pin it against the official SHA256SUMS.txt and a hard-coded sha256/size,
# keep the project page as license evidence, and validate the ZIP
# semantically (member layout, CRC, reference member parses as keystrokes).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="physionet_tappy_keystroke_hold_time_u16"
BASE_URL="https://physionet.org/files/tappy/1.0.0"
PROJECT_PAGE="https://physionet.org/content/tappy/1.0.0/"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
ZIP_NAME="Archived-Data.zip"
ZIP_SIZE=89176393
ZIP_SHA256="d5fb550625211deed5a712705316bb4c79593d752f8403d9dc25e58c8230e580"
SUMS_SHA256="87b669ca48a0a38238f3fe388d21537dd07562c99e18ec2c67a26f4fbfbaa2df"

mkdir -p "$DOWNLOAD_DIR/license_evidence" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID base=$BASE_URL data_root=$DATA_ROOT"

sha_of() { sha256sum "$1" | cut -d' ' -f1; }

# 1. SHA256SUMS.txt (167 bytes), pinned by its own sha256.
SUMS="$DOWNLOAD_DIR/SHA256SUMS.txt"
if [[ ! -s "$SUMS" || "$(sha_of "$SUMS")" != "$SUMS_SHA256" ]]; then
  curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --max-time 120 \
    --max-filesize 10000 --output "$SUMS.part" "$BASE_URL/SHA256SUMS.txt"
  if [[ "$(sha_of "$SUMS.part")" != "$SUMS_SHA256" ]]; then
    echo "SHA256SUMS.txt changed upstream (sha256 $(sha_of "$SUMS.part"))" >&2
    rm -f "$SUMS.part"
    exit 1
  fi
  mv -f "$SUMS.part" "$SUMS"
fi
listed="$(awk -v n="$ZIP_NAME" '$2 == n {print $1}' "$SUMS")"
if [[ "$listed" != "$ZIP_SHA256" ]]; then
  echo "SHA256SUMS.txt does not list the pinned sha256 for $ZIP_NAME" >&2
  exit 1
fi

# 2. Archived-Data.zip (89,176,393 bytes), resumable; physionet.org 302s to
#    the physionet-open S3 bucket.
ZIP="$DOWNLOAD_DIR/$ZIP_NAME"
if [[ -s "$ZIP" && "$(stat -c %s "$ZIP")" == "$ZIP_SIZE" && "$(sha_of "$ZIP")" == "$ZIP_SHA256" ]]; then
  echo "already present and valid: $ZIP"
else
  rm -f "$ZIP"
  for attempt in 1 2 3; do
    if [[ -f "$ZIP.part" && "$(stat -c %s "$ZIP.part")" -gt "$ZIP_SIZE" ]]; then
      rm -f "$ZIP.part"
    fi
    if curl --fail --silent --show-error --location -C - \
        --retry 10 --retry-delay 5 --speed-limit 1024 --speed-time 120 \
        --max-filesize 100000000 --output "$ZIP.part" "$BASE_URL/$ZIP_NAME"; then
      if [[ "$(stat -c %s "$ZIP.part")" == "$ZIP_SIZE" && "$(sha_of "$ZIP.part")" == "$ZIP_SHA256" ]]; then
        mv -f "$ZIP.part" "$ZIP"
        break
      fi
      echo "size/sha256 mismatch on attempt $attempt; restarting from scratch" >&2
      rm -f "$ZIP.part"
    else
      echo "transfer interrupted on attempt $attempt; will resume" >&2
    fi
  done
  if [[ ! -s "$ZIP" ]]; then
    echo "could not fetch a valid $ZIP_NAME" >&2
    exit 1
  fi
fi
echo "zip ok: $ZIP ($ZIP_SIZE bytes, sha256 $ZIP_SHA256)"

# 3. License evidence: project page names ODC-By 1.0, open access, and the DOI.
PAGE="$DOWNLOAD_DIR/license_evidence/tappy_1.0.0_project_page.html"
curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --max-time 120 \
  --max-filesize 4000000 --output "$PAGE.part" "$PROJECT_PAGE"
mv -f "$PAGE.part" "$PAGE"
for needle in "Open Data Commons Attribution License v1.0" "Anyone can access the files" "10.13026/C2K08D"; do
  if ! grep -q -F "$needle" "$PAGE"; then
    echo "project page no longer states: $needle" >&2
    exit 1
  fi
done
echo "license evidence ok: $PROJECT_PAGE names ODC-By 1.0 and DOI 10.13026/C2K08D"

# 4. Semantic validation of the archive.
python3 -I "$RECIPE_DIR/scripts/validate_download.py" --download-dir "$DOWNLOAD_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
