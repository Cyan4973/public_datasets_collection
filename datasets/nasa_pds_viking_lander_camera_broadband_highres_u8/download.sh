#!/usr/bin/env bash
# Fetch the 1,323 pinned Viking Lander broadband high-resolution singlet images
# (PDS4 bundle urn:nasa:pds:vl_image_raw, PDS Geosciences Node) listed in
# sources.tsv: each <name>.img plus its PDS4 <name>.xml label, pinned by size
# and by the MD5 published in the bundle manifest urn-nasa-pds-vl_image_raw.md5.
# Also fetches the selection/rights evidence (bundle readme, both catalogs, the
# data_raw inventory, the bundle MD5 manifest), then validates every product's
# label/array layout and embedded histogram (scripts/check_payload.py).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_pds_viking_lander_camera_broadband_highres_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
RAW_DIR="$DOWNLOAD_DIR/data_raw"
META_DIR="$DOWNLOAD_DIR/meta"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
CHECK="$RECIPE_DIR/scripts/check_payload.py"
BASE="https://pds-geosciences.wustl.edu/viking/urn-nasa-pds-vl_image_raw"
UA="openzl-public-datasets-viking-lander-camera/1.0"
EXPECTED_PRODUCTS=1323
EXPECTED_IMG_BYTES=518531231
EXPECTED_XML_BYTES=10243514

mkdir -p "$RAW_DIR" "$META_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

md5_of() { md5sum "$1" | cut -d' ' -f1; }

# fetch_pinned <url> <target> <size> <md5> <max_bytes>: resumable fetch validated by size and MD5.
# Sets FETCHED=1 when a transfer happened, 0 when a valid cached copy was kept.
FETCHED=0
fetch_pinned() {
  local url="$1" target="$2" size="$3" md5="$4" maxb="$5"
  FETCHED=0
  if [[ -s "$target" && "$(stat -c %s "$target")" == "$size" && "$(md5_of "$target")" == "$md5" ]]; then
    return 0
  fi
  rm -f "$target"
  if [[ -s "$target.part" ]] && (( $(stat -c %s "$target.part") >= size )); then
    rm -f "$target.part"
  fi
  curl --fail --silent --show-error --location -C - \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 --max-filesize "$maxb" \
    --user-agent "$UA" --output "$target.part" "$url"
  local actual
  actual="$(stat -c %s "$target.part")"
  if [[ "$actual" != "$size" || "$(md5_of "$target.part")" != "$md5" ]]; then
    echo "FATAL size/MD5 mismatch for $url (expected $size / $md5, got $actual / $(md5_of "$target.part"))" >&2
    rm -f "$target.part"
    exit 1
  fi
  mv "$target.part" "$target"
  FETCHED=1
}

# Liveness: one-byte range GET on the first pinned image.
first_url="$(awk -F'\t' 'NR==2 {print $11}' "$SOURCES")"
curl --fail --silent --show-error --location --max-time 60 --range 0-0 \
  --user-agent "$UA" --output /dev/null "$first_url"
echo "liveness_ok url=$first_url"

# Selection, checksum and rights evidence (sizes/MD5 pinned at discovery, 2026-12-16).
fetch_pinned "$BASE/readme.txt" "$META_DIR/readme.txt" 3133 254bad8ba120483690272365c0f6d5d2 100000
fetch_pinned "$BASE/urn-nasa-pds-vl_image_raw.md5" "$META_DIR/urn-nasa-pds-vl_image_raw.md5" \
  1952814 31a6f9e7a13af77f82a403733196ab02 10000000
fetch_pinned "$BASE/miscellaneous/vl1_catalog.csv" "$META_DIR/vl1_catalog.csv" \
  847690 df8172a937df0f62673738bd384ac905 10000000
fetch_pinned "$BASE/miscellaneous/vl2_catalog.csv" "$META_DIR/vl2_catalog.csv" \
  725705 a840b3ac4bbf5b256d84552266c4e235 10000000
fetch_pinned "$BASE/data_raw/collection_data_raw_inventory.csv" "$META_DIR/collection_data_raw_inventory.csv" \
  355590 fedce00a6573407b575d915e5843b18c 10000000
# Re-derive the selection from the catalogs and cross-check sources.tsv against
# the bundle MD5 manifest and the collection inventory.
python3 "$CHECK" meta "$DOWNLOAD_DIR" "$SOURCES"

count=0
img_bytes=0
xml_bytes=0
fetched=0
while IFS='|' read -r lander file_name img_url img_size img_md5 xml_url xml_size xml_md5; do
  stem="${file_name%.img}"
  sub="${stem:2:1}xxx"
  dir="$RAW_DIR/lander_$lander/$sub"
  mkdir -p "$dir"
  fetch_pinned "$xml_url" "$dir/$stem.xml" "$xml_size" "$xml_md5" 1000000
  fetched=$((fetched + FETCHED))
  fetch_pinned "$img_url" "$dir/$stem.img" "$img_size" "$img_md5" 20000000
  fetched=$((fetched + FETCHED))
  count=$((count + 1))
  img_bytes=$((img_bytes + img_size))
  xml_bytes=$((xml_bytes + xml_size))
  if (( count % 100 == 0 )); then echo "[$(date -Is)] progress products=$count fetched_files_now=$fetched"; fi
done < <(awk -F'\t' 'NR > 1 {print $1 "|" $2 "|" $11 "|" $12 "|" $13 "|" $14 "|" $15 "|" $16}' "$SOURCES")

if [[ "$count" != "$EXPECTED_PRODUCTS" || "$img_bytes" != "$EXPECTED_IMG_BYTES" || "$xml_bytes" != "$EXPECTED_XML_BYTES" ]]; then
  echo "FATAL unexpected selection totals products=$count img_bytes=$img_bytes xml_bytes=$xml_bytes" \
    "(expected $EXPECTED_PRODUCTS / $EXPECTED_IMG_BYTES / $EXPECTED_XML_BYTES)" >&2
  exit 1
fi

# Semantic validation of every product: label layout, file length = offset + 512*N,
# attached PDS3 label present, embedded histogram vs decoded image.
python3 "$CHECK" products "$DOWNLOAD_DIR" "$SOURCES"
echo "[$(date -Is)] download done dataset=$DATASET_ID products=$count img_bytes=$img_bytes xml_bytes=$xml_bytes fetched_now=$fetched"
