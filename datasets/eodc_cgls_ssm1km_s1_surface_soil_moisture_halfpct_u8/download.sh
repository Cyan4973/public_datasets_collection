#!/usr/bin/env bash
# Download the 524 pinned CGLS SSM1km V1.1.1 tile-day COGs listed in
# sources.tsv (119,677,059 bytes total, 30 Equi7 EU T6 tiles, 2019-04-10 ..
# 2022-04-04) from the anonymous EODC Swift object store
# (objectstore.eodc.eu:2222; plain HTTPS GET, no credentials).
#
# Per object: resumable curl into a .part file, then the local payload must
# match the pinned size and the pinned Swift MD5 (from the container listing),
# and pass `scripts/ssm.py check` (classic TIFF, GDAL COG ghost header, IFD0
# 600x600 uint8 1-band LZW predictor 1, 256x256 tiles, GDAL_NODATA 255,
# Equi7 EU georeference with the tie point of the named tile, block
# leaders/trailers, all 9 tiles LZW-decode to exactly 65,536 bytes, and no
# code outside 0..200 / 241 242 251 252 253 / 255) before it is renamed into
# place. SHA-256 of every accepted file is recorded in download_plan.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="eodc_cgls_ssm1km_s1_surface_soil_moisture_halfpct_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
TILE_DIR="$DOWNLOAD_DIR/tiles"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
CHECKER="$RECIPE_DIR/scripts/ssm.py"
UA="openzl-public-datasets-cgls-ssm1km-download/1.0"
EXPECTED_FILES=524
EXPECTED_BYTES=119677059

mkdir -p "$TILE_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$CHECKER" selftest

# Liveness: one-byte range GET on the first pinned object.
first_url="$(awk -F'\t' 'NR==2{print $7}' "$SOURCES")"
code="$(curl --globoff --silent --show-error --location --range 0-0 --max-time 60 \
  --retry 5 --retry-delay 5 --user-agent "$UA" --output /dev/null --write-out '%{http_code}' "$first_url")"
[[ "$code" = "206" || "$code" = "200" ]] || { echo "liveness check failed http=$code url=$first_url" >&2; exit 1; }
echo "liveness ok http=$code"

validate() {  # path name size md5 tile -> 0 if the local file matches the pin
  local path="$1" name="$2" size="$3" md5="$4" tile="$5" got
  [[ -f "$path" ]] || return 1
  got="$(stat -c %s "$path")"
  [[ "$got" = "$size" ]] || { echo "size mismatch $name got=$got want=$size" >&2; return 1; }
  got="$(md5sum "$path" | awk '{print $1}')"
  [[ "$got" = "$md5" ]] || { echo "md5 mismatch $name got=$got want=$md5" >&2; return 1; }
  python3 -I "$CHECKER" check "$path" "$tile" >/dev/null \
    || { echo "COG layout/content check failed $name" >&2; return 1; }
  return 0
}

plan="$DOWNLOAD_DIR/download_plan.tsv"
printf 'object_name\ttile\tdate\tsize_bytes\tmd5\tsha256\n' > "$plan.tmp"
count=0
bytes=0
fetched=0
while IFS=$'\t' read -r name tile date size md5 last_modified url; do
  [[ "$name" != "object_name" ]] || continue
  case "$name" in
    "$tile"/c_gls_SSM1km_"$date"0000_CEURO_S1CSAR_V1.1.1_EU1K0M_"$tile".tif) ;;
    *) echo "unexpected object name/version in sources.tsv: $name" >&2; exit 1 ;;
  esac
  mkdir -p "$TILE_DIR/$tile"
  target="$TILE_DIR/$tile/$(basename "$name")"
  if validate "$target" "$name" "$size" "$md5" "$tile" 2>/dev/null; then
    :
  else
    rm -f "$target"
    part="$target.part"
    ok=0
    for attempt in 1 2 3 4 5; do
      if [[ -f "$part" ]] && (( $(stat -c %s "$part") > size )); then rm -f "$part"; fi
      if [[ ! -f "$part" || "$(stat -c %s "$part")" -lt "$size" ]]; then
        curl --globoff --fail --silent --show-error --location -C - \
          --retry 10 --retry-delay 5 --retry-all-errors \
          --speed-limit 1024 --speed-time 120 --max-filesize 2000000 \
          --user-agent "$UA" --output "$part" "$url" \
          || { echo "curl failed $name attempt=$attempt" >&2; sleep 5; continue; }
      fi
      if validate "$part" "$name" "$size" "$md5" "$tile"; then
        mv "$part" "$target"
        ok=1
        break
      fi
      echo "invalid payload $name attempt=$attempt; discarding partial file" >&2
      rm -f "$part"
    done
    (( ok == 1 )) || { echo "giving up on $name" >&2; exit 1; }
    fetched=$((fetched + 1))
  fi
  sha="$(sha256sum "$target" | awk '{print $1}')"
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$name" "$tile" "$date" "$size" "$md5" "$sha" >> "$plan.tmp"
  count=$((count + 1))
  bytes=$((bytes + size))
  if (( count % 50 == 0 )); then echo "progress $count/$EXPECTED_FILES bytes=$bytes fetched_this_run=$fetched"; fi
done < "$SOURCES"

[[ "$count" = "$EXPECTED_FILES" ]] || { echo "unexpected file count $count (want $EXPECTED_FILES)" >&2; exit 1; }
[[ "$bytes" = "$EXPECTED_BYTES" ]] || { echo "unexpected byte total $bytes (want $EXPECTED_BYTES)" >&2; exit 1; }
stray="$(find "$TILE_DIR" -type f ! -name 'c_gls_SSM1km_*_CEURO_S1CSAR_V1.1.1_EU1K0M_*.tif' | wc -l)"
[[ "$stray" = "0" ]] || { echo "unexpected extra files in $TILE_DIR" >&2; exit 1; }
nfiles="$(find "$TILE_DIR" -type f | wc -l)"
[[ "$nfiles" = "$EXPECTED_FILES" ]] || { echo "unexpected number of files in $TILE_DIR: $nfiles" >&2; exit 1; }
mv "$plan.tmp" "$plan"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$bytes fetched_this_run=$fetched"
