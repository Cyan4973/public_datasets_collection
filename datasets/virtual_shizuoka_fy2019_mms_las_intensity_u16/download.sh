#!/usr/bin/env bash
# Fetch the 30 pinned Virtual Shizuoka FY2019 MMS Ground zips listed in
# sources.tsv from the public AWS Open Data bucket s3://virtual-shizuoka
# (anonymous HTTPS, ap-northeast-1). Resumable (curl -C -, stall-based abort,
# no --max-time). Every zip must match the pinned byte size and the S3
# multipart ETag (recomputed locally from 16 MiB parts), hold exactly one
# deflated <tile>.las member with the pinned size and CRC-32 (full inflate),
# and that LAS must be 1.2 / point format 3 / 34-byte records with the pinned
# header point count. If sources.tsv pins a SHA-256 it must match too; the
# SHA-256 of every zip is recorded in download_inventory.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ROOT="$DATA_DIR" ;; *) ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="virtual_shizuoka_fy2019_mms_las_intensity_u16"
DOWNLOAD_DIR="$ROOT/downloads/$DATASET_ID"
TILE_DIR="$DOWNLOAD_DIR/tiles"
LOG_DIR="$ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-virtual-shizuoka/1.0"
URL_PREFIX="https://virtual-shizuoka.s3.ap-northeast-1.amazonaws.com/2019/MMS/Ground/08/"
EXPECTED_TILES=30
EXPECTED_BYTES=2304955810

mkdir -p "$TILE_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

fetch() {  # url target
  local url="$1" target="$2"
  curl --globoff --fail --silent --show-error --location -C - \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 \
    --user-agent "$UA" --output "$target.part" "$url"
  mv "$target.part" "$target"
}

inventory="$DOWNLOAD_DIR/download_inventory.tsv"
printf 'tile\tsize_bytes\tetag\tsha256\theader_point_count\turl\n' > "$inventory.tmp"
count=0
bytes=0
while IFS=$'\t' read -r tile key url size etag crc las_bytes opd hdr_points software sha_pinned; do
  [[ "$tile" != "tile" ]] || continue
  [[ "$url" == "$URL_PREFIX"*"/$tile.zip" && "$key" == "2019/MMS/Ground/08/"*"/$tile.zip" ]] || { echo "unexpected url/key for $tile: $url" >&2; exit 1; }
  target="$TILE_DIR/$tile.zip"
  if [[ -f "$target" && "$(stat -L -c %s "$target")" == "$size" ]]; then
    echo "cache_hit $tile bytes=$size"
  else
    rm -f "$target"
    if [[ -f "$target.part" && "$(stat -L -c %s "$target.part")" -gt "$size" ]]; then rm -f "$target.part"; fi
    echo "[$(date -Is)] fetch $tile bytes=$size"
    fetch "$url" "$target" < /dev/null
  fi
  if ! python3 -I "$RECIPE_DIR/scripts/vsz_intensity.py" check --sources "$RECIPE_DIR/sources.tsv" "$tile" "$target" < /dev/null; then
    echo "invalid payload $tile; moved aside so a re-run refetches" >&2
    mv "$target" "$target.invalid"
    exit 1
  fi
  sha="$(sha256sum "$target" | awk '{print $1}')"
  if [[ -n "${sha_pinned:-}" && "$sha_pinned" != "-" && "$sha" != "$sha_pinned" ]]; then
    echo "SHA-256 mismatch for $tile: got $sha, pinned $sha_pinned" >&2
    mv "$target" "$target.invalid"
    exit 1
  fi
  echo "ok $tile sha256=$sha"
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$tile" "$size" "$etag" "$sha" "$hdr_points" "$url" >> "$inventory.tmp"
  count=$((count + 1))
  bytes=$((bytes + size))
done < "$RECIPE_DIR/sources.tsv"

[[ "$count" == "$EXPECTED_TILES" ]] || { echo "unexpected tile count $count" >&2; exit 1; }
[[ "$bytes" == "$EXPECTED_BYTES" ]] || { echo "unexpected total bytes $bytes" >&2; exit 1; }
mv "$inventory.tmp" "$inventory"
echo "[$(date -Is)] download done dataset=$DATASET_ID tiles=$count bytes=$bytes"
