#!/usr/bin/env bash
# Fetch four CC0 Movebank Data Repository packages of Migrate Technology Intigeo geolocators:
#   - DSpace item JSON + bundle listing (license, DOI, pinned bitstream identity)
#   - README.txt and reference-data.csv (pinned size / MD5 / SHA-256)
#   - the raw light-level table (pinned size + published MD5; resumable)
# Tracks, twilights, accessory tables and photos are NOT requested.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="movebank_migrate_intigeo_gls_light_lux_milli_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY=(python3 -I "$RECIPE_DIR/scripts/gls_lux.py")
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
  "elaenia c32b98d9-43cc-4880-806b-4a7475671a69 8f38cd8e-c9d6-4247-9125-bbd1cd1fcaca 28875 420eeb8e9868da39ee70cc5511521a7d 03da76aed7ff697231887d0556b5168bf1ef54928158a60d7ddbd4ea4a1e8677 81122e0b-3446-4b42-b134-76064eb9cedf 7733 090d1d917657e8a554e5b2db47e67a4b ee7588bcabb549f15092cbbc2ac4c65ddb6d9eaa5074a6eef55ba3296572babb ce5988b6-fa89-4c75-811b-bb7d2cfe1ee9 light.csv 238108867 733a0bdf3cada797f5ff5a6438b0c969"
  "capehorn 7ead7721-858c-4be2-8e19-19bde94b8b12 2c824ccb-ff6c-4295-8eef-d4b7126aa94d 37477 7296db52fb10f995dc752c19b03bfe1b bc976bd0236901a530594629cc7cdc7d0beae66ba11db2e2ffd7aba2663c5e33 b5e09b5c-d386-428b-a09e-ec8c628827c2 11931 94f613ae34201bc671a694e20f01b51b f5e42ed89d2dff160040b2d9c8228158281c7f61ea7fa058e070b43f8d0d3f80 c499c4f9-1d88-48ca-942b-ce61d41250b7 light.csv 220231391 d1858b3cc10fb7b611a2d05e87d026ad"
  "rail d7f8abbc-7842-4249-a421-5b072567d996 58b273d1-af72-43c1-9d9d-f54b2184faf2 27274 24b93524c9b4ea5b62f140cd53d60a21 391a5181ee60d8f84ae11286904286f7994c2592c98ab8d8c4b2441fce1d3fcb eed94338-0141-4536-8d6f-62cd96e425d8 4155 bb7502a04eac8594063baf5abd7a4650 3db1cce119489144d49f2f156993592e798379752ec027d36d33df9b85a6be0a a6a7e57d-8087-445d-af9d-3716ab4d79cb light.csv 122987458 7bbec55193a6f7a0d31c70beb33688ea"
  "jaeger 874dbf6c-b8e6-4f55-8b34-9c5c2dc3f0b1 0736231e-33c4-4abe-a8b1-e9288cc0aea5 22413 e30dc1b511484e0ffb6248c4a3ff46fc 4c4b80450dd7a6a616d9c19a0b4af06d876171a9e3ab26e79ed638343a417f56 44271b87-febd-424c-9d89-4241ad9f9062 31364 88544d682c8fa449d4f1a30a889167aa bb4b9cb7bb73375e27bd7e5ed2f92d860d04cb19c5f5c57abe852f9e65b6773c a5b51644-01fa-4631-b069-904f496f7212 light.csv.zip 34515153 2565d8fd75d3141fe5ceaa770041767c"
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
"${PY[@]}" check-meta --data-root "$DATA_ROOT"

# 2. raw light-level tables (resumable; pinned size + DSpace MD5)
for spec in "${PACKAGES[@]}"; do
  read -r pkg _ _ _ _ _ _ _ _ _ lt_u lt_local lt_s lt_m <<< "$spec"
  big_get "$API/bitstreams/$lt_u/content" "$DOWNLOAD_DIR/$pkg/$lt_local" "$lt_s" "$lt_m"
done
"${PY[@]}" check-light --data-root "$DATA_ROOT"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
