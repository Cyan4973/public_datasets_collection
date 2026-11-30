#!/usr/bin/env bash
# Download PhysioNet "Myocardial perfusion scintigraphy image database" 1.0.0:
# the 103 DICOM/ files plus SHA256SUMS.txt, LICENSE.txt and data_description.txt.
# NIfTI/ volumes, masks, demographics.csv and the helper script are NOT fetched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="physionet_mps_czt_spect_volume_i16"
BASE_URL="https://physionet.org/files/myocardial-perfusion-spect/1.0.0"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PINS="$RECIPE_DIR/scripts/dicom_pins.tsv"
UA="openzl-public-datasets-collection/1.0 (physionet mps spect recipe)"
SHA256SUMS_SHA256="9b5512a4e42561a9edf32e80080658147c9a81d454e84d749853a6f771f0eea4"
LICENSE_SHA256="bcdfcd4f31c790e30fb645dc36414907172405897adff329ad379eed85d12017"
DESCRIPTION_SHA256="08fb03bf61f2ce0844386a429e9e0f671d9b342198acfbb5c24e494bee76056b"

mkdir -p "$DOWNLOAD_DIR/DICOM" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID base=$BASE_URL"

fetch_exact() {
  # fetch_exact <url> <output> <sha256> [<size>]
  local url="$1" out="$2" sha="$3" size="${4:-}"
  if [[ -f "$out" ]] && [[ "$(sha256sum "$out" | cut -d' ' -f1)" == "$sha" ]]; then
    return 0
  fi
  rm -f "$out"
  local attempt
  for attempt in 1 2 3; do
    curl -fL -sS -A "$UA" -C - --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 -o "$out.part" "$url" || true
    if [[ -f "$out.part" ]]; then
      if [[ -n "$size" ]] && (( $(stat -c %s "$out.part") > size )); then
        echo "oversized partial for $out; restarting" >&2
        rm -f "$out.part"
        continue
      fi
      if [[ "$(sha256sum "$out.part" | cut -d' ' -f1)" == "$sha" ]]; then
        if [[ -n "$size" ]] && (( $(stat -c %s "$out.part") != size )); then
          echo "size mismatch for $out" >&2
          exit 1
        fi
        mv "$out.part" "$out"
        return 0
      fi
      if [[ -n "$size" ]] && (( $(stat -c %s "$out.part") >= size )); then
        echo "complete-size payload with wrong sha256 for $out; restarting" >&2
        rm -f "$out.part"
      fi
    fi
    sleep 5
  done
  echo "failed to fetch $url with expected sha256 $sha" >&2
  exit 1
}

fetch_exact "$BASE_URL/SHA256SUMS.txt" "$DOWNLOAD_DIR/SHA256SUMS.txt" "$SHA256SUMS_SHA256"
fetch_exact "$BASE_URL/LICENSE.txt" "$DOWNLOAD_DIR/LICENSE.txt" "$LICENSE_SHA256"
fetch_exact "$BASE_URL/data_description.txt" "$DOWNLOAD_DIR/data_description.txt" "$DESCRIPTION_SHA256"
grep -q "Open Database License" "$DOWNLOAD_DIR/LICENSE.txt" || { echo "LICENSE.txt is not ODbL" >&2; exit 1; }
echo "small resources ok (SHA256SUMS.txt, LICENSE.txt=ODbL, data_description.txt)"

count=0
fetched=0
while IFS=$'\t' read -r name size sha; do
  [[ -z "$name" || "$name" == \#* ]] && continue
  out="$DOWNLOAD_DIR/DICOM/$name"
  if [[ -f "$out" ]] && (( $(stat -c %s "$out") == size )) && [[ "$(sha256sum "$out" | cut -d' ' -f1)" == "$sha" ]]; then
    count=$((count + 1))
    continue
  fi
  fetch_exact "$BASE_URL/DICOM/$name" "$out" "$sha" "$size"
  count=$((count + 1))
  fetched=$((fetched + 1))
  if (( fetched % 20 == 0 )); then echo "fetched=$fetched present=$count"; fi
done < "$PINS"
echo "dicom files present=$count newly_fetched=$fetched"

python3 -I "$RECIPE_DIR/scripts/mps_spect.py" check-downloads --download-dir "$DOWNLOAD_DIR" --pins "$PINS"
echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
