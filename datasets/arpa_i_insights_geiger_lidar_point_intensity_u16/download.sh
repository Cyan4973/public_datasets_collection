#!/usr/bin/env bash
# Fetch the 68 pinned ARPA-I INSIGHTS L3 COPC tiles (sources.tsv: 4 tiles in
# each of the 17 sorties) with resumable curl. Every tile is validated for
# exact size, S3 ETag (single-part, i.e. content MD5), LAS 1.4 / PDRF 7 /
# 36-byte records, COPC and LASzip VLRs, and the pinned point count; SHA-256s
# are recorded in downloads/<id>/download_plan.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="arpa_i_insights_geiger_lidar_point_intensity_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
TILE_DIR="$DOWNLOAD_DIR/tiles"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-arpa-i-insights/1.0"
EXPECTED_TILES=68
EXPECTED_BYTES=560203263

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

plan="$DOWNLOAD_DIR/download_plan.tsv"
printf 'sortie\ttile\tlocal_file\tsize_bytes\tetag\tpoint_count\tsha256\turl\n' > "$plan.tmp"
count=0
bytes=0
while IFS=$'\t' read -r sortie tile size etag last_modified url point_count; do
  [[ "$sortie" != "sortie" ]] || continue
  local_name="${tile//\//__}"
  target="$TILE_DIR/$local_name"
  if [[ -s "$target" && "$(stat -c %s "$target")" = "$size" ]]; then
    echo "cache_hit $local_name bytes=$size"
  else
    rm -f "$target"
    echo "fetch $local_name bytes=$size"
    fetch "$url" "$target"
  fi
  if ! actual_sha="$(python3 -I -B "$RECIPE_DIR/scripts/check_payload.py" "$target" "$size" "$etag" "$point_count")"; then
    echo "invalid payload $local_name; moved aside so a re-run refetches" >&2
    mv "$target" "$target.invalid"
    exit 1
  fi
  echo "ok $local_name points=$point_count sha256=$actual_sha"
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$sortie" "$tile" "tiles/$local_name" "$size" \
    "$etag" "$point_count" "$actual_sha" "$url" >> "$plan.tmp"
  count=$((count + 1))
  bytes=$((bytes + size))
done < "$RECIPE_DIR/sources.tsv"

[[ "$count" = "$EXPECTED_TILES" ]] || { echo "unexpected tile count $count" >&2; exit 1; }
[[ "$bytes" = "$EXPECTED_BYTES" ]] || { echo "unexpected tile bytes $bytes" >&2; exit 1; }
mv "$plan.tmp" "$plan"
echo "[$(date -Is)] download done dataset=$DATASET_ID tiles=$count bytes=$bytes"
