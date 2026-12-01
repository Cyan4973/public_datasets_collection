#!/usr/bin/env bash
# Fetch three Movebank Data Repository packages with raw solar-geolocator light levels:
#   shrike  doi:10.5441/001/1.4bt7365c  Pedersen et al. 2020 red-backed shrikes (CC0 1.0)
#   knot    doi:10.5441/001/1.328       Battley, Lisovski & Conklin 2024 Red Knot NZ 2013 (CC BY 4.0)
#   petrel  doi:10.5441/001/1.q4gn4q56  Descamps et al. 2016 Antarctic petrels (CC0 1.0)
# Per package: DSpace item JSON + bundle listing (license, DOI, pinned bitstream identity),
# README.txt and reference-data.csv (pinned size/MD5/SHA-256), and the light-level table
# (pinned size + published MD5; resumable). GPS / track / twilight files are not requested,
# nor the 2017/2018 shrike packages (subsets of the 2020 package).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="movebank_bas_gls_light_level_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY=(python3 -I "$RECIPE_DIR/scripts/gls_light.py")
UA="openzl-public-datasets-movebank/1.0"
API="https://datarepository.movebank.org/server/api/core"
MAX_ATTEMPTS=30

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

small_get() {  # small_get <url> <out> <max_bytes>
  rm -f "$2.part"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --retry-all-errors \
    --connect-timeout 60 --max-time 300 --max-filesize "$3" --user-agent "$UA" \
    --output "$2.part" "$1" < /dev/null
  mv "$2.part" "$2"
}

check_pinned() {  # check_pinned <file> <size> <md5> <sha256|"">
  local f="$1" size md5 sha
  size="$(stat -c %s "$f")"
  if [ "$size" -ne "$2" ]; then echo "FATAL: $f size $size != $2" >&2; return 1; fi
  md5="$(md5sum "$f" | cut -d' ' -f1)"
  if [ "$md5" != "$3" ]; then echo "FATAL: $f md5 $md5 != $3" >&2; return 1; fi
  sha="$(sha256sum "$f" | cut -d' ' -f1)"
  if [ -n "$4" ] && [ "$sha" != "$4" ]; then echo "FATAL: $f sha256 $sha != $4" >&2; return 1; fi
  echo "pinned ok: ${f#$DATA_ROOT/} size=$size md5=$md5 sha256=$sha"
}

big_get() {  # big_get <url> <out> <size> <md5>  (resumable, stall-bounded, no hard time limit)
  local url="$1" out="$2" size="$3" md5="$4" attempt=0 have
  if [ -f "$out" ] && check_pinned "$out" "$size" "$md5" ""; then
    echo "cache_hit ${out#$DATA_ROOT/}"
    return 0
  fi
  rm -f "$out"
  while :; do
    have=0
    [ -f "$out.part" ] && have="$(stat -c %s "$out.part")"
    if [ "$have" -eq "$size" ]; then break; fi
    if [ "$have" -gt "$size" ]; then echo "oversized partial; restarting"; rm -f "$out.part"; continue; fi
    attempt=$((attempt + 1))
    if [ "$attempt" -gt "$MAX_ATTEMPTS" ]; then
      echo "FATAL: ${out#$DATA_ROOT/} incomplete after $MAX_ATTEMPTS attempts ($have of $size bytes)" >&2
      return 1
    fi
    echo "[$(date -Is)] fetching ${out#$DATA_ROOT/} from offset $have (attempt $attempt)"
    if ! curl --fail --silent --show-error --location -C - --retry 10 --retry-delay 5 \
        --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
        --max-filesize $((size + 4096)) --user-agent "$UA" \
        --output "$out.part" "$url" < /dev/null; then
      echo "curl interrupted (attempt $attempt); resuming"
      sleep $((attempt < 6 ? 5 * attempt : 30))
    fi
  done
  if ! check_pinned "$out.part" "$size" "$md5" ""; then
    rm -f "$out.part"
    return 1
  fi
  mv "$out.part" "$out"
}

# pkg item_uuid readme_uuid readme_size readme_md5 readme_sha256 ref_uuid ref_size ref_md5 ref_sha256 light_uuid light_local light_size light_md5
PACKAGES=(
  "shrike 611b90bd-37ae-47cf-b505-a60981ff8e8c 1981e142-b4f9-4130-ac81-5e018d895c26 35029 666de245fa86230490fdef34998b45ce 3ac1a25f32886f6636862c50a43d13f4647667cb4d6d9ebf207da6b9bba00109 efd85ee2-db50-4f5f-80ad-3a15165ad8d7 21992 c1ebf645dea0acb2ae8f5aa2cbbe33e8 6edcea5ff3141882fc882f70fed5a7019dbf0dae56a47456c58db64e40fc9524 04563917-7bdf-4880-954e-de7f9457702e light.csv.zip 41118193 a3fcf351acc1d28fe32ed93be54f6c56"
  "knot d7e55b39-7f25-4656-8dab-d2b2ce8d8305 f16ee158-4af8-4c5f-847a-0e11a01f45a3 20484 8ba3b7605771d8faee2933c2967ceb04 d55bd6990fd268192ea33b9b8c011d229d2620ca0017e309f88403f7c06b5b0a 2a6bd466-1962-4395-8b36-ed952f1a0b23 1851 423fe9c23efc2975a1c69f9b45aa76ae 64c89be4b566dab346d336be4a4531cbe158fd5311d5813f1fed4d2042904b29 54d0019a-1236-4690-b5de-259075dc3eb2 light.csv 78043472 2dda6c4b04ed7eeaf7fe70efa30e5ebc"
  "petrel cd578716-fe99-4c5d-9974-d6d764d0165b 8bff2a5b-e9ca-4e87-aca9-f9b86bd76cb4 14126 8dc9f669b07943a1533fd1f366b66156 d4a228496e49668d7925c90a8f7f8a53d1f6c58bd85d4848be9b228abc305db4 57d3f2ce-d718-4720-b003-b04a3de07371 50157 f1d03f30c616e5210299ecfdcb17667a 737053fc3b714fe6c26e88732b8f9e80decdad6300b6333e02e6683b215dfff1 ecc1a898-0844-42c3-906c-095fbc7c8789 light.csv.zip 26178684 d5ec9637be4f17c71b3a9f8034bc9bc1"
)

# 1. metadata, README, reference data for every package (cheap; validated before the big files)
for spec in "${PACKAGES[@]}"; do
  read -r pkg item rd_u rd_s rd_m rd_h rf_u rf_s rf_m rf_h _ _ _ _ <<< "$spec"
  d="$DOWNLOAD_DIR/$pkg"
  mkdir -p "$d"
  small_get "$API/items/$item" "$d/item.json" 2000000
  small_get "$API/items/$item/bundles?embed=bitstreams" "$d/bundles.json" 2000000
  small_get "$API/bitstreams/$rd_u/content" "$d/README.txt" 200000
  check_pinned "$d/README.txt" "$rd_s" "$rd_m" "$rd_h"
  small_get "$API/bitstreams/$rf_u/content" "$d/reference-data.csv" 200000
  check_pinned "$d/reference-data.csv" "$rf_s" "$rf_m" "$rf_h"
done
"${PY[@]}" check-item --data-root "$DATA_ROOT"
"${PY[@]}" check-readme --data-root "$DATA_ROOT"
"${PY[@]}" check-ref --data-root "$DATA_ROOT"

# 2. light-level tables (resumable)
for spec in "${PACKAGES[@]}"; do
  read -r pkg _ _ _ _ _ _ _ _ _ lt_u lt_local lt_s lt_m <<< "$spec"
  big_get "$API/bitstreams/$lt_u/content" "$DOWNLOAD_DIR/$pkg/$lt_local" "$lt_s" "$lt_m"
done
"${PY[@]}" check-light --data-root "$DATA_ROOT"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
