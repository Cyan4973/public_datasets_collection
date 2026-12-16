#!/usr/bin/env bash
# Download the 44 pinned NOAA OCS BlueTopo 4 m (BH*) tile GeoTIFFs listed in
# sources.tsv (304,904,153 bytes total) from the public AWS Open Data (NODD)
# bucket noaa-ocs-nationalbathymetry-pds (anonymous HTTPS GET, us-east-1).
#
# Per file: a HEAD request must report the pinned Content-Length and ETag
# (detects re-issued tiles before any transfer), then resumable curl into a
# .part file, then the local payload must match the pinned size, the pinned S3
# ETag (plain md5, or md5 of 8 MiB part md5s for the 12 multipart uploads),
# the pinned GeoTIFF layout (classic LE TIFF, IFD0 = pinned width x height,
# 3 x float32 pixel-interleaved, Deflate, predictor 1, 512 x 512 tiles,
# 4.0 m ModelPixelScale, GDAL_NODATA nan) and every Deflate tile must inflate
# to exactly 512*512*12 bytes (zlib adler32 checked) before it is renamed into
# place. SHA-256 of each accepted file is recorded in download_plan.tsv.
# sources.tsv was produced by discover.sh (not re-run here).
#
# BlueTopo tiles are periodically re-issued under a new _YYYYMMDD key; if a
# pinned key is gone or its HEAD differs, this script stops and discover.sh
# must be re-run to re-pin the selection.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="noaa_ocs_bluetopo_4m_bathymetry_elevation_f32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
TILE_DIR="$DOWNLOAD_DIR/tiles"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
CHECKER="$RECIPE_DIR/scripts/bluetopo.py"
UA="openzl-public-datasets-bluetopo-download/1.0"
EXPECTED_FILES=44
EXPECTED_BYTES=304904153

mkdir -p "$TILE_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$CHECKER" selftest

[[ "$(head -1 "$SOURCES")" = "$(printf 'tile_id\tsorted_index\tkey\tsize_bytes\tetag\tlast_modified\twidth\theight\tvalid_percent\tstat_min\tstat_max\tvertical_crs\tcontributors\turl')" ]] \
  || { echo "unexpected sources.tsv header" >&2; exit 1; }

# Liveness: one-byte range GET on the first pinned object.
first_url="$(awk -F'\t' 'NR==2{print $14}' "$SOURCES")"
code="$(curl --globoff --silent --show-error --location --range 0-0 --max-time 60 \
  --retry 5 --retry-delay 5 --user-agent "$UA" --output /dev/null --write-out '%{http_code}' "$first_url")"
[[ "$code" = "206" || "$code" = "200" ]] || { echo "liveness check failed http=$code url=$first_url" >&2; exit 1; }
echo "liveness ok http=$code"

validate() {  # path name size etag width height -> 0 if the local file matches the pin
  local path="$1" name="$2" size="$3" etag="$4" width="$5" height="$6"
  [[ -f "$path" ]] || return 1
  local got
  got="$(stat -c %s "$path")"
  [[ "$got" = "$size" ]] || { echo "size mismatch $name got=$got want=$size" >&2; return 1; }
  python3 -I "$CHECKER" check-file "$path" --etag "$etag" --width "$width" --height "$height" >/dev/null \
    || { echo "ETag/GeoTIFF layout/inflate check failed $name" >&2; return 1; }
  return 0
}

remote_matches() {  # url size etag -> 0 if HEAD reports the pinned size and ETag
  local url="$1" size="$2" etag="$3" hdr len tag
  hdr="$(curl --globoff --silent --show-error --head --location --max-time 60 \
    --retry 5 --retry-delay 5 --user-agent "$UA" "$url" | tr -d '\r')"
  len="$(printf '%s\n' "$hdr" | awk -F': ' 'tolower($1)=="content-length"{v=$2} END{print v}')"
  tag="$(printf '%s\n' "$hdr" | awk -F': ' 'tolower($1)=="etag"{v=$2} END{print v}' | tr -d '"')"
  [[ "$len" = "$size" && "$tag" = "$etag" ]] && return 0
  echo "remote object changed or missing: $url content-length=$len etag=$tag (pinned $size $etag); re-run discover.sh" >&2
  return 1
}

plan="$DOWNLOAD_DIR/download_plan.tsv"
printf 'tile_id\tfilename\tsize_bytes\tetag\tsha256\turl\n' > "$plan.tmp"
count=0
bytes=0
fetched=0
while IFS=$'\t' read -r tile_id sorted_index key size etag last_modified width height valid_pct smin smax vcrs ncontrib url; do
  [[ "$tile_id" != "tile_id" ]] || continue
  name="${key##*/}"
  [[ "$key" =~ ^BlueTopo/${tile_id}/BlueTopo_${tile_id}_[0-9]{8}\.tiff$ && "$tile_id" == BH* ]] \
    || { echo "bad sources row $tile_id $key" >&2; exit 1; }
  target="$TILE_DIR/$name"
  if validate "$target" "$name" "$size" "$etag" "$width" "$height" 2>/dev/null; then
    echo "already present and valid: $name"
  else
    rm -f "$target"
    remote_matches "$url" "$size" "$etag" || exit 1
    part="$target.part"
    ok=0
    for attempt in 1 2 3 4 5; do
      if [[ -f "$part" ]] && (( $(stat -c %s "$part") > size )); then rm -f "$part"; fi
      if [[ ! -f "$part" || "$(stat -c %s "$part")" -lt "$size" ]]; then
        echo "fetching $name ($size bytes) attempt=$attempt"
        curl --globoff --fail --silent --show-error --location -C - \
          --retry 10 --retry-delay 5 --retry-all-errors \
          --speed-limit 1024 --speed-time 120 --max-filesize 40000000 \
          --user-agent "$UA" --output "$part" "$url" \
          || { echo "curl failed $name attempt=$attempt" >&2; sleep 5; continue; }
      fi
      if validate "$part" "$name" "$size" "$etag" "$width" "$height"; then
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
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$tile_id" "$name" "$size" "$etag" "$sha" "$url" >> "$plan.tmp"
  count=$((count + 1))
  bytes=$((bytes + size))
  echo "ok $name size=$size sha256=$sha"
done < "$SOURCES"

[[ "$count" = "$EXPECTED_FILES" ]] || { echo "unexpected file count $count (want $EXPECTED_FILES)" >&2; exit 1; }
[[ "$bytes" = "$EXPECTED_BYTES" ]] || { echo "unexpected byte total $bytes (want $EXPECTED_BYTES)" >&2; exit 1; }
stray="$(find "$TILE_DIR" -type f ! -name 'BlueTopo_BH*.tiff' | wc -l)"
[[ "$stray" = "0" ]] || { echo "unexpected extra files in $TILE_DIR" >&2; exit 1; }
mv "$plan.tmp" "$plan"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$bytes fetched_this_run=$fetched"
