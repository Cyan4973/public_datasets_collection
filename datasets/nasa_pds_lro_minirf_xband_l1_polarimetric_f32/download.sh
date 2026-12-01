#!/usr/bin/env bash
# Download the 90 pinned LRO Mini-RF X-band baseline Level-1 CDR strips
# (sources.tsv: detached PDS3 .lbl + headerless 4-band PC_REAL .img) from the
# NASA PDS Geosciences Node. Labels and images are MD5-pinned (volume MD5 lists
# lromrf_000N_2512xx.md5); every label is validated (BASELINE_X, 7140 MHz,
# BANDS=4 SAMPLE_INTERLEAVED PC_REAL, the four BAND_NAMEs, raster size) and
# every image is size/MD5 checked and decoded (finiteness, intensity sign and
# the cross-product bound |Re+jIm|^2 <= H*V) before it is accepted.
# Resumable (curl -C -, stall-based limits).
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_pds_lro_minirf_xband_l1_polarimetric_f32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
TOOL="$RECIPE_DIR/scripts/minirf.py"
BASE="https://pds-geosciences.wustl.edu/lro/lro-l-mrflro-4-cdr-v1"
EXPECTED_PRODUCTS=90
EXPECTED_IMG_BYTES=430615312
UA="openzl-public-datasets-minirf-l1/1.0"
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

pinned_bytes=$(awk -F'\t' 'NR > 1 { s += $4 } END { print s }' "$SOURCES")
pinned_count=$(awk -F'\t' 'NR > 1 { n++ } END { print n }' "$SOURCES")
if [ "$pinned_bytes" != "$EXPECTED_IMG_BYTES" ] || [ "$pinned_count" != "$EXPECTED_PRODUCTS" ]; then
  echo "FATAL: sources.tsv lists $pinned_count products / $pinned_bytes bytes, expected $EXPECTED_PRODUCTS / $EXPECTED_IMG_BYTES" >&2
  exit 1
fi

# Liveness and range support: one-byte range GET on the first pinned image.
read -r first_product first_dir first_bytes < <(awk -F'\t' 'NR == 2 { print $1, $2, $4 }' "$SOURCES")
live_headers="$DOWNLOAD_DIR/liveness.headers"
"${CURL_SMALL[@]}" --max-time 120 --range 0-0 --dump-header "$live_headers" --output /dev/null \
  "$BASE/$first_dir/$first_product.img" < /dev/null
if ! grep -qiE "^content-range: bytes 0-0/${first_bytes}[[:space:]]*$" "$live_headers"; then
  echo "FATAL: $first_product.img size changed or byte ranges unsupported" >&2
  cat "$live_headers" >&2
  exit 1
fi
rm -f "$live_headers"
echo "liveness=ok first=$first_product.img bytes=$first_bytes"

# Drop strips left over from an earlier pin set (generated download data only):
# any lxb_*.lbl/.img/.part under lromrf_000N/ whose product is not in sources.tsv.
pinned_names="$(awk -F'\t' 'NR > 1 { print $1 }' "$SOURCES")"
pruned=0
if [ -d "$DOWNLOAD_DIR" ]; then
  while IFS= read -r -d '' f; do
    base="$(basename "$f")"
    stem="${base%%.*}"
    if ! grep -qxF "$stem" <<< "$pinned_names"; then
      rm -f "$f"
      pruned=$((pruned + 1))
    fi
  done < <(find "$DOWNLOAD_DIR" -path "$DOWNLOAD_DIR/lromrf_000[1-5]/*" -type f -name 'lxb_*' -print0)
  find "$DOWNLOAD_DIR" -mindepth 1 -type d -empty -delete
fi
echo "pruned_unpinned_files=$pruned"

n=0
while IFS=$'\t' read -r product rel_dir orbit img_bytes img_md5 lbl_md5 lines line_samples; do
  [ "$product" = "product" ] && continue
  n=$((n + 1))
  case "$product" in lxb_[0-9][0-9][0-9][0-9][0-9]_1cd_xiu_*_v1) ;; *) echo "FATAL: unexpected product id $product" >&2; exit 1 ;; esac
  case "$rel_dir" in lromrf_000[1-5]/data/sar/[0-9]*_[0-9]*/level1) ;; *) echo "FATAL: unexpected directory $rel_dir" >&2; exit 1 ;; esac
  dir="$DOWNLOAD_DIR/$rel_dir"
  mkdir -p "$dir"

  label="$dir/$product.lbl"
  if [ ! -f "$label" ] || [ "$(file_md5 "$label")" != "$lbl_md5" ]; then
    rm -f "$label.part"
    "${CURL_SMALL[@]}" --output "$label.part" "$BASE/$rel_dir/$product.lbl" < /dev/null
    if [ "$(file_md5 "$label.part")" != "$lbl_md5" ]; then
      echo "FATAL: $product.lbl MD5 differs from the pin" >&2
      rm -f "$label.part"
      exit 1
    fi
    mv "$label.part" "$label"
  fi
  python3 -I "$TOOL" check-label --sources "$SOURCES" --product "$product" --label "$label" < /dev/null

  img="$dir/$product.img"
  if [ "$(file_size "$img")" = "$img_bytes" ] && [ "$(file_md5 "$img")" = "$img_md5" ]; then
    echo "have $n/$pinned_count $product bytes=$img_bytes"
    continue
  fi
  rm -f "$img"
  part="$img.part"
  if [ "$(file_size "$part")" -gt "$img_bytes" ]; then
    rm -f "$part"
  fi
  for attempt in 1 2 3 4 5 6 7 8; do
    [ "$(file_size "$part")" = "$img_bytes" ] && break
    if "${CURL_BIG[@]}" --continue-at - --output "$part" "$BASE/$rel_dir/$product.img" < /dev/null; then
      break
    fi
    echo "retry product=$product attempt=$attempt have=$(file_size "$part")/$img_bytes" >&2
    if [ "$(file_size "$part")" -gt "$img_bytes" ]; then
      rm -f "$part"
    fi
    sleep $((attempt * 15))
  done
  if [ "$(file_size "$part")" != "$img_bytes" ]; then
    echo "FATAL: $product.img is $(file_size "$part") bytes, expected $img_bytes" >&2
    exit 1
  fi
  if ! python3 -I "$TOOL" check-img --sources "$SOURCES" --product "$product" --label "$label" --img "$part" < /dev/null; then
    echo "FATAL: $product.img failed size/MD5/semantic validation; removing the file" >&2
    rm -f "$part"
    exit 1
  fi
  mv "$part" "$img"
  echo "fetched $n/$pinned_count $product orbit=$orbit ${lines}x${line_samples} bytes=$img_bytes"
done < "$SOURCES"

if [ "$n" != "$EXPECTED_PRODUCTS" ]; then
  echo "FATAL: expected $EXPECTED_PRODUCTS pinned products, processed $n" >&2
  exit 1
fi
du -sb "$DOWNLOAD_DIR" | awk '{print "download_bytes=" $1}'
echo "[$(date -Is)] download done dataset=$DATASET_ID products=$n"
