#!/usr/bin/env bash
# Fetch the 950 pinned LCROSS NIR1 RAW frames (PDS volume LCRO_0001, PDS Imaging
# Node) listed in sources.tsv: each 349,920-byte .IMG plus its detached PDS3 .LBL,
# and the volume's NIR1 RAW index table/label and dataset catalog (pinned by size
# and SHA-256). Validates the selection against the index and every frame's size
# and label layout (scripts/check_payload.py), and records SHA256SUMS.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_pds_lcross_nir1_raw_video_frames_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
INDEX_DIR="$DOWNLOAD_DIR/index"
FRAME_DIR="$DOWNLOAD_DIR/frames"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
CHECK="$RECIPE_DIR/scripts/check_payload.py"
BASE="https://planetarydata.jpl.nasa.gov/img/data/lcross/LCRO_0001"
UA="openzl-public-datasets-lcross-nir1/1.0"
FRAME_BYTES=349920
EXPECTED_PRODUCTS=950

mkdir -p "$INDEX_DIR" "$FRAME_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

sha_of() { sha256sum "$1" | cut -d' ' -f1; }

# fetch <url> <target> <size or ''> <sha256 or ''> <max_bytes>
# Resumable fetch into <target>.part, validated by size and/or SHA-256 when pinned.
# Sets FETCHED=1 when a transfer happened, 0 when a valid cached copy was kept.
FETCHED=0
fetch() {
  local url="$1" target="$2" size="$3" sum="$4" maxb="$5"
  FETCHED=0
  if [[ -s "$target" ]] \
     && [[ -z "$size" || "$(stat -c %s "$target")" == "$size" ]] \
     && [[ -z "$sum" || "$(sha_of "$target")" == "$sum" ]]; then
    return 0
  fi
  rm -f "$target"
  if [[ -n "$size" && -s "$target.part" ]] && (( $(stat -c %s "$target.part") >= size )); then
    rm -f "$target.part"
  fi
  [[ -z "$size" ]] && rm -f "$target.part"
  curl --fail --silent --show-error --location -C - \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 --max-filesize "$maxb" \
    --user-agent "$UA" --output "$target.part" "$url"
  local actual
  actual="$(stat -c %s "$target.part")"
  if [[ -n "$size" && "$actual" != "$size" ]]; then
    echo "FATAL size mismatch for $url (expected $size, got $actual)" >&2
    rm -f "$target.part"; exit 1
  fi
  if [[ -n "$sum" && "$(sha_of "$target.part")" != "$sum" ]]; then
    echo "FATAL SHA-256 mismatch for $url (expected $sum, got $(sha_of "$target.part"))" >&2
    rm -f "$target.part"; exit 1
  fi
  mv "$target.part" "$target"
  FETCHED=1
}

# Liveness: one-byte range GET on the first pinned frame.
first_url="$(awk -F'\t' 'NR==2 {print $6}' "$SOURCES")"
curl --fail --silent --show-error --location --max-time 60 --range 0-0 \
  --user-agent "$UA" --output /dev/null "$first_url"
echo "liveness_ok url=$first_url"

# Volume-level selection and semantics evidence (pinned 2026-12-24, Last-Modified 2010-06-09).
fetch "$BASE/INDEX/NIR1_RAW_INDEX.TAB" "$INDEX_DIR/NIR1_RAW_INDEX.TAB" 691476 \
  934990e5f435c04a8960b36bca54a08f8d12fc324ce5f6dc2e8eabc7c316907d 2000000
fetch "$BASE/INDEX/NIR1_RAW_INDEX.LBL" "$INDEX_DIR/NIR1_RAW_INDEX.LBL" 4413 \
  173d0f8b50649595478a45b78320d0b486d8e2db65da3006d1128530b37af244 100000
fetch "$BASE/CATALOG/NIR1_RAW_DS.CAT" "$INDEX_DIR/NIR1_RAW_DS.CAT" 11289 \
  d99e09328924f713e9619d5ecb208a7209cf79c20d02fb90c2780827396da9f7 100000
python3 "$CHECK" meta "$DOWNLOAD_DIR" "$SOURCES"

count=0
fetched=0
while IFS='|' read -r product_id img_url img_size img_sha lbl_url lbl_sha; do
  if [[ "$img_size" != "$FRAME_BYTES" ]]; then
    echo "FATAL sources.tsv size $img_size for $product_id" >&2; exit 1
  fi
  fetch "$lbl_url" "$FRAME_DIR/$product_id.LBL" "" "$lbl_sha" 100000
  fetched=$((fetched + FETCHED))
  fetch "$img_url" "$FRAME_DIR/$product_id.IMG" "$img_size" "$img_sha" 1000000
  fetched=$((fetched + FETCHED))
  count=$((count + 1))
  # Polite request rate for ~1,900 small files.
  if (( FETCHED )); then sleep 0.2; fi
  if (( count % 100 == 0 )); then echo "[$(date -Is)] progress products=$count fetched_files_now=$fetched"; fi
done < <(awk -F'\t' 'NR > 1 {print $5 "|" $6 "|" $7 "|" $8 "|" $9 "|" $10}' "$SOURCES")

if [[ "$count" != "$EXPECTED_PRODUCTS" ]]; then
  echo "FATAL expected $EXPECTED_PRODUCTS products, iterated $count" >&2; exit 1
fi

# Semantic validation of every frame (exact size, label layout vs index row,
# pinned SHA-256 when present) and SHA256SUMS record.
python3 "$CHECK" products "$DOWNLOAD_DIR" "$SOURCES"
echo "[$(date -Is)] download done dataset=$DATASET_ID products=$count fetched_now=$fetched"
