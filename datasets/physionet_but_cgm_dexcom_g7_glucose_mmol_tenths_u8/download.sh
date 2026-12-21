#!/usr/bin/env bash
# Fetch only the BUT CGM release metadata and the 63 pinned *_CGM.csv files.
# Never fetches the ECG/ACC/HR day files.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="physionet_but_cgm_dexcom_g7_glucose_mmol_tenths_u8"
BASE_URL="https://physionet.org/files/but-cgm/1.0.0"
DOWNLOAD_DIR="$REPO_ROOT/$DATA_DIR/downloads/$DATASET_ID"
META_DIR="$DOWNLOAD_DIR/meta"
CGM_DIR="$DOWNLOAD_DIR/cgm"
LOG_DIR="$REPO_ROOT/$DATA_DIR/logs/$DATASET_ID"
UA="openzl-public-datasets-but-cgm-download/1.0"

mkdir -p "$META_DIR" "$CGM_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

fetch() {  # fetch <url> <target> <max_bytes>
  local url="$1" target="$2" max_bytes="$3"
  curl --globoff --fail --silent --show-error --location \
    --retry 5 --retry-delay 3 --retry-all-errors \
    --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
    --max-filesize "$max_bytes" --user-agent "$UA" \
    --output "$target.part" "$url"
  mv "$target.part" "$target"
}

fetch_pinned() {  # fetch_pinned <url> <target> <size> <sha256>
  local url="$1" target="$2" size="$3" sha="$4"
  if [[ -s "$target" && "$(stat -c %s "$target")" = "$size" ]] \
    && [[ "$(sha256sum "$target" | awk '{print $1}')" = "$sha" ]]; then
    echo "cache_hit bytes=$size file=$(basename "$target")"
    return 0
  fi
  rm -f "$target"
  echo "fetch bytes=$size url=$url"
  fetch "$url" "$target" $((size + 1024))
  local actual_size actual_sha
  actual_size="$(stat -c %s "$target")"
  actual_sha="$(sha256sum "$target" | awk '{print $1}')"
  if [[ "$actual_size" != "$size" || "$actual_sha" != "$sha" ]]; then
    echo "pin mismatch file=$(basename "$target") size=$actual_size sha256=$actual_sha (expected $size $sha)" >&2
    rm -f "$target"
    exit 1
  fi
}

# Release metadata (pinned) and the root directory listing (folder-count cross-check).
fetch_pinned "$BASE_URL/SHA256SUMS.txt" "$META_DIR/SHA256SUMS.txt" 240780 \
  e340391f80a2aa336e4d3b242eae14a997aed7b914ff35e104b16283a79a86c1
fetch_pinned "$BASE_URL/LICENSE.txt" "$META_DIR/LICENSE.txt" 14842 \
  9a78e7f22742dde9f66ae235ec793ba2212019dc4d0ced75c4da09ced0b35fb2
fetch_pinned "$BASE_URL/data_completness.csv" "$META_DIR/data_completness.csv" 2504 \
  fc7e5af5930ba97756347e74aa3a2abc672abe66f660f4c9d95f99803d5ce14f
echo "fetch root listing"
fetch "$BASE_URL/" "$META_DIR/root_listing.html" 1000000
folders="$(grep -o 'href="[0-9]\{6\}/"' "$META_DIR/root_listing.html" | sort -u | wc -l)"
[[ "$folders" = 65 ]] || { echo "root listing has $folders measurement folders, expected 65" >&2; exit 1; }

count=0
bytes=0
while IFS=$'\t' read -r mid filename size_bytes sha256 data_rows url; do
  [[ "$mid" != "measurement_id" ]] || continue
  [[ "$url" = "$BASE_URL/$mid/${mid}_CGM.csv" && "$filename" = "${mid}_CGM.csv" ]] || {
    echo "unexpected sources.tsv row for $mid" >&2; exit 1; }
  fetch_pinned "$url" "$CGM_DIR/$filename" "$size_bytes" "$sha256"
  count=$((count + 1))
  bytes=$((bytes + size_bytes))
done < "$RECIPE_DIR/sources.tsv"

[[ "$count" = 63 ]] || { echo "unexpected CGM file count $count" >&2; exit 1; }
[[ "$bytes" = 4413185 ]] || { echo "unexpected CGM byte total $bytes" >&2; exit 1; }

# Semantic validation: folder/CGM-set cross-checks, strict CSV parse, pinned row counts.
python3 -I "$RECIPE_DIR/scripts/but_cgm.py" check-download \
  --repo-root "$REPO_ROOT" --data-dir "$DATA_DIR" --sources "$RECIPE_DIR/sources.tsv"

echo "[$(date -Is)] download done dataset=$DATASET_ID cgm_files=$count cgm_bytes=$bytes"
