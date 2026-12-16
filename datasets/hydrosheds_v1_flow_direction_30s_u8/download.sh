#!/usr/bin/env bash
# Download the six pinned HydroSHEDS v1 30 arc-second flow-direction (DIR)
# zips (af, as, au, eu, na, sa) from data.hydrosheds.org (Backblaze B2 bucket
# hydrosheds-v1-dir). Each zip is fetched with resumable curl into a .part
# file, then checked for exact size, the Backblaze SHA-1 (x-bz-content-sha1),
# the SHA-256 pin when one is recorded, and its contents (scripts/hydrodir.py
# check-zip: exactly hyd_<region>_dir_30s.tif + the TechDoc PDF, both stored,
# pinned member sizes and CRC32s, GeoTIFF tags BitsPerSample 8 / SampleFormat 1
# / Compression 5 / Predictor 1 / GDAL_NODATA 255, pinned raster size, origin
# and tile count, and a decode of the largest tile to D8 codes only) before it
# is renamed into place. SHA-256 of every accepted zip goes to download_plan.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hydrosheds_v1_flow_direction_30s_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
CHECKER="$RECIPE_DIR/scripts/hydrodir.py"
BASE_URL="https://data.hydrosheds.org/file/hydrosheds-v1-dir"
UA="openzl-public-datasets-hydrosheds-dir-download/1.0"
EXPECTED_BYTES=66424567

# region  size_bytes  backblaze_sha1  sha256 (pinned 2026-12-16 from the first download; "-" would skip the check)
PINS="af 14601343 a61f55c56f88bce83105a9cee0622bab89eebdb8 01bbc541d53c46da1b8c51a7244b806d06c7651f3fe32dca5d9764fcf8bed8d2
as 12215300 b381e8ca9ad168251a15a949bfe657e29a3cc193 c0fee7feabe13822515014e41205d3f8888788f423d060b5d111ac4a38f07406
au 7179698 d842e6513e08b1ada21f93201e46f34bc647bff8 3939b25bd6144e67077ee2a20712e8c2c1551aaf0faf8fa1585998ecb5f21bf1
eu 12603455 8cdef70bd90f44368c70bef6c68668ac1d666a67 3f96e70c8a8d67fd073407466065604d96f8affe64601614e341e96fa3c963e3
na 10475242 06b72a5502fb25dedc9c028a9754b1f6d3717f1b a0d15bde15517d3f0f70bcf5e8551be6b19fe592fd74e70cc80b29d2345efd9c
sa 9349529 592b9e2fe001589e0ae6df0c713abba8fb067a04 cb66a9c35a40c7a92eacb286ef8365a8f6fb5b4d59301bcd51437b1540294eb7"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# Liveness: one-byte range GET on the first pinned object.
code="$(curl --silent --show-error --location --range 0-0 --max-time 60 \
  --retry 5 --retry-delay 5 --user-agent "$UA" --output /dev/null --write-out '%{http_code}' \
  "$BASE_URL/hyd_af_dir_30s.zip")"
[[ "$code" = "206" || "$code" = "200" ]] || { echo "liveness check failed http=$code" >&2; exit 1; }
echo "liveness ok http=$code"

validate() {  # path region size sha1 sha256 -> 0 if the local file matches the pins
  local path="$1" region="$2" size="$3" sha1="$4" sha256="$5"
  [[ -f "$path" ]] || return 1
  [[ "$(stat -c %s "$path")" = "$size" ]] || { echo "size mismatch region=$region got=$(stat -c %s "$path") want=$size" >&2; return 1; }
  [[ "$(sha1sum "$path" | awk '{print $1}')" = "$sha1" ]] || { echo "sha1 mismatch region=$region" >&2; return 1; }
  if [[ "$sha256" != "-" ]]; then
    [[ "$(sha256sum "$path" | awk '{print $1}')" = "$sha256" ]] || { echo "sha256 mismatch region=$region" >&2; return 1; }
  fi
  python3 -I "$CHECKER" check-zip "$path" "$region" || { echo "zip/GeoTIFF content check failed region=$region" >&2; return 1; }
  return 0
}

plan="$DOWNLOAD_DIR/download_plan.tsv"
printf 'region\tfilename\tsize_bytes\tsha1\tsha256\turl\n' > "$plan.tmp"
total=0
while read -r region size sha1 sha256pin; do
  [[ -n "$region" ]] || continue
  fname="hyd_${region}_dir_30s.zip"
  url="$BASE_URL/$fname"
  target="$DOWNLOAD_DIR/$fname"
  if validate "$target" "$region" "$size" "$sha1" "$sha256pin" >/dev/null 2>&1; then
    echo "region=$region already present and valid"
  else
    rm -f "$target"
    part="$target.part"
    ok=0
    for attempt in 1 2 3 4 5; do
      if [[ -f "$part" ]] && (( $(stat -c %s "$part") > size )); then rm -f "$part"; fi
      if [[ ! -f "$part" ]] || (( $(stat -c %s "$part") < size )); then
        curl --fail --silent --show-error --location -C - \
          --retry 10 --retry-delay 5 --retry-all-errors \
          --speed-limit 1024 --speed-time 120 --max-filesize 20000000 \
          --user-agent "$UA" --output "$part" "$url" \
          || { echo "curl failed region=$region attempt=$attempt" >&2; sleep 5; continue; }
      fi
      if validate "$part" "$region" "$size" "$sha1" "$sha256pin"; then
        mv "$part" "$target"
        ok=1
        break
      fi
      echo "invalid payload region=$region attempt=$attempt; discarding partial file" >&2
      rm -f "$part"
    done
    (( ok == 1 )) || { echo "giving up on region=$region" >&2; exit 1; }
    echo "region=$region fetched bytes=$size"
  fi
  sha256="$(sha256sum "$target" | awk '{print $1}')"
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$region" "$fname" "$size" "$sha1" "$sha256" "$url" >> "$plan.tmp"
  total=$((total + size))
done <<< "$PINS"

[[ "$total" = "$EXPECTED_BYTES" ]] || { echo "unexpected byte total $total (want $EXPECTED_BYTES)" >&2; exit 1; }
stray="$(find "$DOWNLOAD_DIR" -maxdepth 1 -type f ! -name 'hyd_*_dir_30s.zip' ! -name 'download_plan.tsv*' | wc -l)"
[[ "$stray" = "0" ]] || { echo "unexpected extra files in $DOWNLOAD_DIR" >&2; exit 1; }
mv "$plan.tmp" "$plan"
cat "$plan"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=6 bytes=$total"
