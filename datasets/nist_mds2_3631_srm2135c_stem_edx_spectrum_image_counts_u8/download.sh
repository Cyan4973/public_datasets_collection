#!/usr/bin/env bash
# Download the NIST mds2-3631 (SRM 2135c EDX tomography tilt series) release:
#   * 3631_README.txt (2,001 bytes, sha256 pinned; license/fair-use statement
#     and acquisition parameters)
#   * NIST_SRM_2135c_EDX_Tomography.zip (133,237,554 bytes, sha256 pinned from
#     the NIST record's component checksum), resumable curl into a .part file.
# The zip is accepted only if its size and sha256 match, it holds exactly the
# 37 members EDX_SI_{0,5,...,180}.hdf5 with valid CRC-32s, and each of the 10
# selected members is an HDF5 file whose HyperSpy metadata names the expected
# tilt ('<k-90>Tilt.spd', or 'Tilt10.spd' for +10 deg).  Anything else is deleted and the script fails.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nist_mds2_3631_srm2135c_stem_edx_spectrum_image_counts_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE="https://data.nist.gov/od/ds/mds2-3631"
ZIP_NAME="NIST_SRM_2135c_EDX_Tomography.zip"
ZIP_SIZE=133237554
ZIP_SHA256="cb82fdd62c52b40065d1709e0218b0b8720b2a6899fba017068b336b1709b9f9"
README_NAME="3631_README.txt"
README_SHA256="26bb9d2f37ef4cc0c9c3532211e9d1a690857edb272b9b46a33fd6810383a0f3"
UA="openzl-public-datasets/1.0 ($DATASET_ID)"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

CURL=(curl --globoff --fail --silent --show-error --location --retry 10 --retry-delay 5
      --retry-all-errors --connect-timeout 30 --speed-limit 1024 --speed-time 120 --user-agent "$UA")

# ------------------------------------------------------------------ README
readme="$DOWNLOAD_DIR/$README_NAME"
if ! { [[ -f "$readme" ]] && echo "$README_SHA256  $readme" | sha256sum -c --status -; }; then
  rm -f "$readme.part"
  "${CURL[@]}" --max-filesize 100000 --output "$readme.part" "$BASE/$README_NAME"
  if ! echo "$README_SHA256  $readme.part" | sha256sum -c --status -; then
    echo "FATAL: README sha256 mismatch (got $(sha256sum "$readme.part" | cut -c1-64))" >&2
    rm -f "$readme.part"; exit 1
  fi
  mv "$readme.part" "$readme"
fi
grep -qF "This data is publicly available according to the NIST statements of" "$readme" \
  || { echo "FATAL: README lacks the NIST public-availability statement" >&2; exit 1; }
grep -qF "Energy resolution: 10 eV/channel" "$readme" \
  || { echo "FATAL: README lacks the 10 eV/channel acquisition parameter" >&2; exit 1; }
echo "README ok: sha256=$README_SHA256"

# --------------------------------------------------------------------- zip
zip="$DOWNLOAD_DIR/$ZIP_NAME"
if [[ -f "$zip" ]]; then
  if python3 -I "$RECIPE_DIR/scripts/check_zip.py" "$zip" "$ZIP_SIZE" "$ZIP_SHA256"; then
    echo "[$(date -Is)] download done dataset=$DATASET_ID (zip already present and valid)"
    exit 0
  fi
  echo "existing zip invalid; re-downloading" >&2
  rm -f "$zip"
fi
part="$zip.part"
if [[ -f "$part" ]] && (( $(stat -c %s "$part") > ZIP_SIZE )); then
  echo "partial file larger than the pinned size; discarding" >&2
  rm -f "$part"
fi
# One-byte liveness probe before the resumable transfer.
"${CURL[@]}" --range 0-0 --output /dev/null "$BASE/$ZIP_NAME"
"${CURL[@]}" --continue-at - --output "$part" "$BASE/$ZIP_NAME"
got="$(stat -c %s "$part")"
if [[ "$got" != "$ZIP_SIZE" ]]; then
  echo "FATAL: downloaded $got bytes, pinned size is $ZIP_SIZE" >&2
  (( got > ZIP_SIZE )) && rm -f "$part"
  exit 1
fi
if ! python3 -I "$RECIPE_DIR/scripts/check_zip.py" "$part" "$ZIP_SIZE" "$ZIP_SHA256"; then
  echo "FATAL: downloaded zip rejected; deleted" >&2
  rm -f "$part"; exit 1
fi
mv "$part" "$zip"
echo "[$(date -Is)] download done dataset=$DATASET_ID zip_bytes=$ZIP_SIZE sha256=$ZIP_SHA256"
