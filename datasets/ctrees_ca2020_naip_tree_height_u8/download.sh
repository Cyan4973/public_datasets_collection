#!/usr/bin/env bash
# Download the 7 pinned CTrees California 2020 tree-height COGs listed in
# sources.tsv (585,570,569 bytes total) from the public AWS Open Data bucket
# ctrees-tree-height-ca-2020 (plain anonymous HTTPS GET, no extra headers).
#
# Per file: a HEAD request must report the pinned Content-Length and ETag
# (detects upstream revisions before any transfer), then resumable curl into a
# .part file, then the local payload must match the pinned size, the pinned
# S3 ETag (single-part multipart upload: md5(md5(file)) + "-1"), and the pinned
# COG layout (BigTIFF magic 43, IFD0 width/height, uint8, LZW, predictor 2,
# 512x512 tiles, GDAL_NODATA 255, SCALE_FACTOR 2.5, overview IFDs, GDAL block
# leaders/trailers, first and last tile LZW-decodable) before it is renamed into
# place. SHA-256 of each accepted file is recorded in download_plan.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ctrees_ca2020_naip_tree_height_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
TILE_DIR="$DOWNLOAD_DIR/tiles"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
CHECKER="$RECIPE_DIR/scripts/ctrees_cog.py"
UA="openzl-public-datasets-ctrees-download/1.0"
EXPECTED_FILES=7
EXPECTED_BYTES=585570569

mkdir -p "$TILE_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# Liveness: one-byte range GET on the first pinned object.
first_url="$(awk -F'\t' 'NR==2{print $8}' "$SOURCES")"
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
  got="$(python3 -I "$CHECKER" etag "$path")"
  [[ "$got" = "$etag" ]] || { echo "ETag mismatch $name got=$got want=$etag" >&2; return 1; }
  python3 -I "$CHECKER" check-header "$path" "$width" "$height" >/dev/null \
    || { echo "COG layout check failed $name" >&2; return 1; }
  return 0
}

remote_matches() {  # url size etag -> 0 if HEAD reports the pinned size and ETag
  local url="$1" size="$2" etag="$3" hdr len tag
  hdr="$(curl --globoff --silent --show-error --head --location --max-time 60 \
    --retry 5 --retry-delay 5 --user-agent "$UA" "$url" | tr -d '\r')"
  len="$(printf '%s\n' "$hdr" | awk -F': ' 'tolower($1)=="content-length"{v=$2} END{print v}')"
  tag="$(printf '%s\n' "$hdr" | awk -F': ' 'tolower($1)=="etag"{v=$2} END{print v}' | tr -d '"')"
  [[ "$len" = "$size" && "$tag" = "$etag" ]] && return 0
  echo "remote object changed: $url content-length=$len etag=$tag (pinned $size $etag)" >&2
  return 1
}

plan="$DOWNLOAD_DIR/download_plan.tsv"
printf 'filename\tregion\tsize_bytes\tetag\tsha256\turl\n' > "$plan.tmp"
count=0
bytes=0
fetched=0
while IFS=$'\t' read -r name region size etag last_modified width height url; do
  [[ "$name" != "filename" ]] || continue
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
          --speed-limit 1024 --speed-time 120 --max-filesize 120000000 \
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
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$name" "$region" "$size" "$etag" "$sha" "$url" >> "$plan.tmp"
  count=$((count + 1))
  bytes=$((bytes + size))
  echo "ok $name region=$region size=$size sha256=$sha"
done < "$SOURCES"

[[ "$count" = "$EXPECTED_FILES" ]] || { echo "unexpected file count $count (want $EXPECTED_FILES)" >&2; exit 1; }
[[ "$bytes" = "$EXPECTED_BYTES" ]] || { echo "unexpected byte total $bytes (want $EXPECTED_BYTES)" >&2; exit 1; }
stray="$(find "$TILE_DIR" -type f ! -name '*_tree_height.tif' | wc -l)"
[[ "$stray" = "0" ]] || { echo "unexpected extra files in $TILE_DIR" >&2; exit 1; }
mv "$plan.tmp" "$plan"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$bytes fetched_this_run=$fetched"
