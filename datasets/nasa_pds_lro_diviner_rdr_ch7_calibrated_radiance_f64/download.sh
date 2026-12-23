#!/usr/bin/env bash
# Download the 96 pinned LRO Diviner calibrated RDR 10-minute products
# (sources.tsv: zip + PDS3 .lbl + PDS4 .xml) and DLRE_RDR.FMT from the NASA PDS
# Geosciences Node (lro-l-dlre-4-rdr-v1/lrodlr_1001). Resumable (curl -C -,
# stall-based limits, no --max-time on the big files). Every file is MD5
# pinned from the collection list lrodlr_1001_261216.md5; every zip is also
# size pinned and fully inflated and parsed (check-zip) before acceptance.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_pds_lro_diviner_rdr_ch7_calibrated_radiance_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
TOOL="$RECIPE_DIR/scripts/diviner_rdr.py"
BASE="https://pds-geosciences.wustl.edu/lro/lro-l-dlre-4-rdr-v1/lrodlr_1001"
FMT_BYTES=17595
FMT_SHA256="31951ce1163e31d2152d38a19e26f8b1159d3e287c1f2a5a5a4abf3d735edb70"
EXPECTED_PRODUCTS=96
UA="openzl-public-datasets-diviner-rdr/1.0"
CURL_SMALL=(curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors
  --max-time 300 --user-agent "$UA")
CURL_BIG=(curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors
  --speed-limit 1024 --speed-time 120 --user-agent "$UA")

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$TOOL" self-test < /dev/null

file_size() { stat -c %s "$1" 2>/dev/null || echo 0; }
file_md5() { md5sum "$1" | cut -d' ' -f1; }

# Liveness and range support: one-byte range GET on the first pinned zip.
read -r first_product first_dir _regime first_bytes < <(awk -F'\t' 'NR == 2 { print $1, $2, $3, $4 }' "$SOURCES")
live_headers="$DOWNLOAD_DIR/liveness.headers"
"${CURL_SMALL[@]}" --max-time 120 --range 0-0 --dump-header "$live_headers" --output /dev/null \
  "$BASE/data/$first_dir/${first_product}_rdr.zip" < /dev/null
if ! grep -qiE "^content-range: bytes 0-0/${first_bytes}[[:space:]]*$" "$live_headers"; then
  echo "FATAL: ${first_product}_rdr.zip size changed or byte ranges unsupported" >&2
  cat "$live_headers" >&2
  exit 1
fi
rm -f "$live_headers"
echo "liveness=ok first=${first_product}_rdr.zip bytes=$first_bytes"

# 1. Table structure file.
fmt="$DOWNLOAD_DIR/dlre_rdr.fmt"
if [ "$(file_size "$fmt")" != "$FMT_BYTES" ] || [ "$(sha256sum "$fmt" | cut -d' ' -f1)" != "$FMT_SHA256" ]; then
  rm -f "$fmt.part"
  "${CURL_SMALL[@]}" --output "$fmt.part" "$BASE/label/dlre_rdr.fmt" < /dev/null
  if [ "$(file_size "$fmt.part")" != "$FMT_BYTES" ] || [ "$(sha256sum "$fmt.part" | cut -d' ' -f1)" != "$FMT_SHA256" ]; then
    echo "FATAL: dlre_rdr.fmt changed upstream (size/SHA-256 differ from the pin)" >&2
    exit 1
  fi
  mv "$fmt.part" "$fmt"
fi
python3 -I "$TOOL" check-fmt --fmt "$fmt" < /dev/null

fetch_small() {  # url dest md5
  local url="$1" dest="$2" md5="$3"
  if [ -f "$dest" ] && [ "$(file_md5 "$dest")" = "$md5" ]; then
    return 0
  fi
  rm -f "$dest.part"
  "${CURL_SMALL[@]}" --output "$dest.part" "$url" < /dev/null
  if [ "$(file_md5 "$dest.part")" != "$md5" ]; then
    echo "FATAL: $(basename "$dest") MD5 differs from the pin" >&2
    rm -f "$dest.part"
    exit 1
  fi
  mv "$dest.part" "$dest"
}

# 2. Labels and zips.
total=$(($(wc -l < "$SOURCES") - 1))
n=0
while IFS=$'\t' read -r product rel_dir regime zip_bytes zip_md5 tab_bytes rows lbl_md5 xml_md5 _rest; do
  [ "$product" = "product" ] && continue
  n=$((n + 1))
  case "$product" in 201[56][01][0-9][0-3][0-9][0-2][0-9][0-5]0) ;; *) echo "FATAL: unexpected product id $product" >&2; exit 1 ;; esac
  case "$rel_dir" in "${product:0:4}/${product:0:6}/${product:0:8}") ;; *) echo "FATAL: unexpected directory $rel_dir" >&2; exit 1 ;; esac
  dir="$DOWNLOAD_DIR/$rel_dir"
  mkdir -p "$dir"
  url="$BASE/data/$rel_dir/${product}_rdr"

  fetch_small "$url.lbl" "$dir/${product}_rdr.lbl" "$lbl_md5"
  fetch_small "$url.xml" "$dir/${product}_rdr.xml" "$xml_md5"
  python3 -I "$TOOL" check-label --sources "$SOURCES" --product "$product" --label "$dir/${product}_rdr.lbl" < /dev/null

  zip="$dir/${product}_rdr.zip"
  if [ "$(file_size "$zip")" = "$zip_bytes" ] && [ "$(file_md5 "$zip")" = "$zip_md5" ]; then
    echo "have $n/$total $product regime=$regime bytes=$zip_bytes"
    continue
  fi
  rm -f "$zip"
  part="$zip.part"
  if [ "$(file_size "$part")" -gt "$zip_bytes" ]; then
    rm -f "$part"
  fi
  for attempt in 1 2 3 4 5 6 7 8; do
    [ "$(file_size "$part")" = "$zip_bytes" ] && break
    if "${CURL_BIG[@]}" --continue-at - --output "$part" "$url.zip" < /dev/null; then
      break
    fi
    echo "retry product=$product attempt=$attempt have=$(file_size "$part")/$zip_bytes" >&2
    if [ "$(file_size "$part")" -gt "$zip_bytes" ]; then
      rm -f "$part"
    fi
    sleep $((attempt * 15))
  done
  if [ "$(file_size "$part")" != "$zip_bytes" ]; then
    echo "FATAL: ${product}_rdr.zip is $(file_size "$part") bytes, expected $zip_bytes" >&2
    exit 1
  fi
  if ! python3 -I "$TOOL" check-zip --sources "$SOURCES" --product "$product" --zip "$part" < /dev/null; then
    echo "FATAL: ${product}_rdr.zip failed size/MD5/semantic validation; removing the file" >&2
    rm -f "$part"
    exit 1
  fi
  mv "$part" "$zip"
  echo "fetched $n/$total $product regime=$regime bytes=$zip_bytes rows=$rows"
done < "$SOURCES"

if [ "$n" != "$EXPECTED_PRODUCTS" ]; then
  echo "FATAL: expected $EXPECTED_PRODUCTS pinned products, processed $n" >&2
  exit 1
fi
du -sb "$DOWNLOAD_DIR" | awk '{print "download_bytes=" $1}'
echo "[$(date -Is)] download done dataset=$DATASET_ID products=$n"
