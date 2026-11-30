#!/usr/bin/env bash
# Fetch ONLY the open CSV-output ZIP of GDR submission 1561 (Utah FORGE well
# 16B(78)-32, Sanvean bit sensors + NOV BlackBox HF), plus the submission page
# (license evidence) and the ReadMe. The password-protected sibling archive
# "Sanvean Data with Black Box added - GC Filesets.zip" is never fetched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="gdr_forge_16b_sanvean_blackbox_downhole_drilling_mechanics_f64"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

BASE="https://gdr.openei.org"
ZIP_URL="$BASE/files/1561/Sanvean%20Data%20with%20Black%20Box%20OUTPUT%20DATA.zip"
ZIP_PATH="$DOWNLOAD_DIR/Sanvean_Data_with_Black_Box_OUTPUT_DATA.zip"
ZIP_SIZE=179545537
# Whole-file SHA-256 is pinned (recorded 2026-11-30 build phase); identity is also
# pinned by size, central-directory SHA-256 and every member CRC32 (preflight).
ZIP_SHA256="${ZIP_SHA256:-99d2909157042a30678a1bd03ea4b70090cecb4fd4daa59762d7ab20b5fb592b}"
README_SHA256="2dda46fca7a156b0e4bd007feeea2f4161c6c45863d85726c08fd3a9ef7446da"

python3 -I "$RECIPE_DIR/scripts/forge_bbhf.py" selftest

fetch_small() {
  local target="$1" url="$2"
  rm -f "$target.part"
  curl --globoff --fail --silent --show-error --location \
    --retry 5 --retry-all-errors --retry-delay 5 --connect-timeout 30 \
    --max-time 300 --max-filesize 5000000 \
    --user-agent "openzl-public-datasets/1.0" --output "$target.part" "$url"
  [[ -s "$target.part" ]] || { echo "empty response for $url" >&2; exit 1; }
  mv "$target.part" "$target"
}

# License / provenance evidence.
fetch_small "$DOWNLOAD_DIR/gdr_submission_1561.html" "$BASE/submissions/1561"
grep -q '"license": "https://creativecommons.org/licenses/by/4.0/"' "$DOWNLOAD_DIR/gdr_submission_1561.html" \
  || { echo "submission page no longer declares CC BY 4.0" >&2; exit 1; }
grep -q "Sanvean Data with Black Box OUTPUT DATA.zip" "$DOWNLOAD_DIR/gdr_submission_1561.html" \
  || { echo "submission page no longer lists the OUTPUT DATA zip" >&2; exit 1; }
fetch_small "$DOWNLOAD_DIR/ReadMe.txt" "$BASE/files/1561/ReadMe.txt"
[[ "$(sha256sum "$DOWNLOAD_DIR/ReadMe.txt" | awk '{print $1}')" == "$README_SHA256" ]] \
  || { echo "ReadMe.txt sha256 changed" >&2; exit 1; }

# Main archive: resumable, stall-bounded.
if [[ -f "$ZIP_PATH" && "$(stat -c %s "$ZIP_PATH")" == "$ZIP_SIZE" ]]; then
  echo "reuse $(basename "$ZIP_PATH") bytes=$ZIP_SIZE"
else
  rm -f "$ZIP_PATH"
  part="$ZIP_PATH.part"
  ok=0
  for attempt in 1 2 3 4 5 6 7 8; do
    have=0
    [[ -f "$part" ]] && have="$(stat -c %s "$part")"
    if (( have > ZIP_SIZE )); then
      echo "partial larger than expected; restarting"
      rm -f "$part"; have=0
    fi
    if (( have < ZIP_SIZE )); then
      curl --globoff --fail --silent --show-error --location -C - \
        --retry 10 --retry-delay 5 --connect-timeout 30 \
        --speed-limit 1024 --speed-time 120 \
        --user-agent "openzl-public-datasets/1.0" --output "$part" "$ZIP_URL" || {
          echo "curl attempt $attempt failed (have $(stat -c %s "$part" 2>/dev/null || echo 0) of $ZIP_SIZE bytes)"
          sleep $((attempt * 5))
          continue
        }
    fi
    if [[ "$(stat -c %s "$part")" == "$ZIP_SIZE" ]]; then
      mv "$part" "$ZIP_PATH"; ok=1; break
    fi
    echo "size mismatch after attempt $attempt ($(stat -c %s "$part")); restarting"
    rm -f "$part"
  done
  [[ "$ok" == 1 ]] || { echo "failed to fetch $ZIP_URL" >&2; exit 1; }
fi

sha="$(sha256sum "$ZIP_PATH" | awk '{print $1}')"
echo "$sha  $(basename "$ZIP_PATH")" > "$DOWNLOAD_DIR/zip.sha256"
echo "zip sha256=$sha bytes=$ZIP_SIZE"
if [[ -n "$ZIP_SHA256" && "$sha" != "$ZIP_SHA256" ]]; then
  echo "zip sha256 mismatch: $sha != $ZIP_SHA256" >&2
  exit 1
fi

# Semantic validation: size, central-directory hash, member names/CRC32/sizes,
# no encryption, full CRC check of every member, CSV header with all channels.
python3 -I "$RECIPE_DIR/scripts/forge_bbhf.py" preflight --zip "$ZIP_PATH"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
