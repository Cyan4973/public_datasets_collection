#!/usr/bin/env bash
# Download the pinned Copernicus DEM GLO-30 Public editing-mask (EDM) COGs
# listed in sources.tsv (26 objects, 6,649,751 bytes) plus the bucket's
# tileList.txt (1,110,900 bytes, selection provenance) and the licence
# INFO/eula_F.pdf (117,522 bytes) from the public AWS Open Data bucket
# copernicus-dem-30m (anonymous HTTPS GET; the bucket owner pays egress).
#
# Validation (semantic, not just transport):
#   * tileList.txt must match its pinned size and MD5 (= S3 ETag), and every
#     pinned tile must still be listed in it;
#   * eula_F.pdf must match its pinned size and MD5 and start with %PDF;
#   * each EDM object: exact pinned size, MD5 equal to the pinned single-part
#     S3 ETag (taken from the bucket listing at authoring time), then
#     `edm_cog.py check`: classic LE TIFF, GDAL COG ghost header (IFDS_BEFORE_DATA,
#     uint32 block leaders, 4-byte trailers), IFD0 = pinned width x 3600, uint8,
#     SampleFormat 1, Deflate, predictor 2, 1024x1024 tiles, every tile
#     inflates to 1024*1024 bytes, and every decoded pixel is in the documented
#     EDM code table 0..13. Only then is the .part file renamed into place.
#   * SHA-256 of every accepted file is recorded in download_plan.tsv and
#     re-checked by build/verify via the MD5 pin.
# Total expected download: 7,878,173 bytes. Resumable (curl -C -), stall-bounded
# (--speed-limit/--speed-time), no --max-time on transfers.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="aws_copernicus_dem_glo30_editing_mask_codes_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
TILE_DIR="$DOWNLOAD_DIR/tiles"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
CHECKER="$RECIPE_DIR/scripts/edm_cog.py"
BASE="https://copernicus-dem-30m.s3.amazonaws.com"
UA="openzl-public-datasets-copdem-edm-download/1.0"
EXPECTED_TILES=26
EXPECTED_TILE_BYTES=6649751
TILELIST_SIZE=1110900
TILELIST_MD5="637fe75ddf7615ba853dd83caf05cd82"
EULA_KEY="Copernicus_DSM_COG_10_N45_00_E006_00_DEM/INFO/eula_F.pdf"
EULA_SIZE=117522
EULA_MD5="cbe4c15f0b316b4ba78addc2eee88022"

mkdir -p "$TILE_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# Liveness: one-byte range GET on tileList.txt.
code="$(curl --globoff --silent --show-error --location --range 0-0 --max-time 60 \
  --retry 5 --retry-delay 5 --user-agent "$UA" --output /dev/null --write-out '%{http_code}' "$BASE/tileList.txt")"
[[ "$code" = "206" || "$code" = "200" ]] || { echo "liveness check failed http=$code" >&2; exit 1; }
echo "liveness ok http=$code"

fetch() {  # url dest size md5 [extra validation command...]
  local url="$1" dest="$2" size="$3" md5="$4"
  shift 4
  local part="$dest.part" got
  if [[ -f "$dest" ]] && [[ "$(stat -c %s "$dest")" = "$size" ]] \
     && [[ "$(md5sum "$dest" | awk '{print $1}')" = "$md5" ]] && { (( $# == 0 )) || "$@" "$dest" >/dev/null; }; then
    echo "already present and valid: $(basename "$dest")"
    return 0
  fi
  rm -f "$dest"
  for attempt in 1 2 3 4 5; do
    if [[ -f "$part" ]] && (( $(stat -c %s "$part") > size )); then rm -f "$part"; fi
    if [[ ! -f "$part" || "$(stat -c %s "$part")" -lt "$size" ]]; then
      echo "fetching $(basename "$dest") ($size bytes) attempt=$attempt"
      curl --globoff --fail --silent --show-error --location -C - \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 --max-filesize 50000000 \
        --user-agent "$UA" --output "$part" "$url" \
        || { echo "curl failed $(basename "$dest") attempt=$attempt" >&2; sleep 5; continue; }
    fi
    got="$(stat -c %s "$part")"
    if [[ "$got" != "$size" ]]; then
      echo "size mismatch $(basename "$dest") got=$got want=$size" >&2; rm -f "$part"; continue
    fi
    got="$(md5sum "$part" | awk '{print $1}')"
    if [[ "$got" != "$md5" ]]; then
      echo "MD5/ETag mismatch $(basename "$dest") got=$got want=$md5" >&2; rm -f "$part"; continue
    fi
    if (( $# > 0 )) && ! "$@" "$part"; then
      echo "semantic validation failed $(basename "$dest")" >&2; rm -f "$part"; continue
    fi
    mv "$part" "$dest"
    return 0
  done
  echo "giving up on $url" >&2
  return 1
}

is_pdf() { [[ "$(head -c 4 "$1")" = "%PDF" ]]; }

fetch "$BASE/tileList.txt" "$DOWNLOAD_DIR/tileList.txt" "$TILELIST_SIZE" "$TILELIST_MD5"
fetch "$BASE/$EULA_KEY" "$DOWNLOAD_DIR/eula_F.pdf" "$EULA_SIZE" "$EULA_MD5" is_pdf

plan="$DOWNLOAD_DIR/download_plan.tsv"
printf 'filename\tkey\tsize_bytes\tmd5\tsha256\n' > "$plan.tmp"
for f in tileList.txt eula_F.pdf; do
  printf '%s\t-\t%s\t%s\t%s\n' "$f" "$(stat -c %s "$DOWNLOAD_DIR/$f")" \
    "$(md5sum "$DOWNLOAD_DIR/$f" | awk '{print $1}')" "$(sha256sum "$DOWNLOAD_DIR/$f" | awk '{print $1}')" >> "$plan.tmp"
done

count=0
bytes=0
while IFS=$'\t' read -r tile filename key size md5 width height line stratum ovc ovs; do
  [[ "$tile" != "tile" ]] || continue
  dir="${key%%/*}"
  grep -qxF "$dir" <(tr -d '\r' < "$DOWNLOAD_DIR/tileList.txt") \
    || { echo "$dir is not listed in tileList.txt" >&2; exit 1; }
  fetch "$BASE/$key" "$TILE_DIR/$filename" "$size" "$md5" \
    python3 -I "$CHECKER" check "$width" "$height"
  sha="$(sha256sum "$TILE_DIR/$filename" | awk '{print $1}')"
  printf '%s\t%s\t%s\t%s\t%s\n' "$filename" "$key" "$size" "$md5" "$sha" >> "$plan.tmp"
  count=$((count + 1))
  bytes=$((bytes + size))
  echo "ok $filename ${width}x${height} size=$size sha256=$sha"
done < "$SOURCES"

[[ "$count" = "$EXPECTED_TILES" ]] || { echo "unexpected tile count $count (want $EXPECTED_TILES)" >&2; exit 1; }
[[ "$bytes" = "$EXPECTED_TILE_BYTES" ]] || { echo "unexpected tile byte total $bytes (want $EXPECTED_TILE_BYTES)" >&2; exit 1; }
stray="$(find "$TILE_DIR" -type f ! -name '*_EDM.tif' | wc -l)"
[[ "$stray" = "0" ]] || { echo "unexpected extra files in $TILE_DIR" >&2; exit 1; }
mv "$plan.tmp" "$plan"
echo "[$(date -Is)] download done dataset=$DATASET_ID tiles=$count tile_bytes=$bytes"
