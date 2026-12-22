#!/usr/bin/env bash
# Fetch the 60 pinned NOAA NGS 2019 U.S. Virgin Islands topobathy COPC tiles
# (sources.tsv) plus the project metadata XML. Resumable curl; every tile is
# validated for size, S3 ETag (content MD5), LAS 1.4 / PDRF 6 / 30-byte
# records / scale 0.01, the pinned point count and the pinned header Z offset;
# SHA-256s are recorded in download_plan.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="noaa_ngs_usvi2019_topobathy_vq880gii_laz_z_i32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
TILE_DIR="$DOWNLOAD_DIR/tiles"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-noaa-usvi-topobathy/1.0"
META_URL="https://noaa-nos-coastal-lidar-pds.s3.amazonaws.com/laz/geoid18/9413/metadata_2019_ngs_topobathy_USVI.xml"
META_SIZE=66200
META_SHA256="9406ec22343a2d43f38505974a88f8b6986a03f776827705737c41ab8b997817"
EXPECTED_TILES=60
EXPECTED_BYTES=736507407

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

# Project metadata (lineage: Riegl VQ-880-G II, Leading Edge Geomatics; constraints).
meta="$DOWNLOAD_DIR/metadata_2019_ngs_topobathy_USVI.xml"
if [[ ! -s "$meta" || "$(stat -c %s "$meta")" != "$META_SIZE" ]]; then
  rm -f "$meta"
  fetch "$META_URL" "$meta"
fi
[[ "$(stat -c %s "$meta")" = "$META_SIZE" ]] || { echo "metadata size mismatch" >&2; exit 1; }
[[ "$(sha256sum "$meta" | awk '{print $1}')" = "$META_SHA256" ]] || { echo "metadata SHA-256 mismatch" >&2; exit 1; }
grep -q "Riegl VQ-880-G II" "$meta" || { echo "metadata lacks sensor lineage" >&2; exit 1; }
grep -q "Access Constraints: None" "$meta" || { echo "metadata lacks access-constraint statement" >&2; exit 1; }

plan="$DOWNLOAD_DIR/download_plan.tsv"
printf 'block\ttile\tlocal_file\tsize_bytes\tetag\tpoint_count\tz_offset\tsha256\turl\n' > "$plan.tmp"
count=0
bytes=0
while IFS=$'\t' read -r block tile size etag last_modified url point_count z_offset; do
  [[ "$block" != "block" ]] || continue
  local_name="${tile//\//__}"
  target="$TILE_DIR/$local_name"
  if [[ -s "$target" && "$(stat -c %s "$target")" = "$size" ]]; then
    echo "cache_hit $local_name bytes=$size"
  else
    rm -f "$target"
    echo "fetch $local_name bytes=$size"
    fetch "$url" "$target"
  fi
  if ! actual_sha="$(python3 -I "$RECIPE_DIR/scripts/check_payload.py" "$target" "$size" "$etag" "$point_count" "$z_offset")"; then
    echo "invalid payload $local_name; moved aside so a re-run refetches" >&2
    mv "$target" "$target.invalid"
    exit 1
  fi
  echo "ok $local_name points=$point_count z_offset=$z_offset sha256=$actual_sha"
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$block" "$tile" "tiles/$local_name" "$size" \
    "$etag" "$point_count" "$z_offset" "$actual_sha" "$url" >> "$plan.tmp"
  count=$((count + 1))
  bytes=$((bytes + size))
done < "$RECIPE_DIR/sources.tsv"

[[ "$count" = "$EXPECTED_TILES" ]] || { echo "unexpected tile count $count" >&2; exit 1; }
[[ "$bytes" = "$EXPECTED_BYTES" ]] || { echo "unexpected tile bytes $bytes" >&2; exit 1; }
mv "$plan.tmp" "$plan"
echo "[$(date -Is)] download done dataset=$DATASET_ID tiles=$count bytes=$bytes"
