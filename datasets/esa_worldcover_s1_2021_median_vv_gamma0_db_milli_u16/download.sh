#!/usr/bin/env bash
# Fetch, for each of the 40 pinned 1x1-degree tiles of the ESA WorldCover
# Sentinel-1 2021 v200 GAMMA0 median composite (anonymous S3, CC BY 4.0):
#   1. the first 131,072 bytes (all five IFDs; sha256-pinned), and
#   2. only the contiguous byte span of internal overview IFD 2 (3000x3000,
#      9 deflate tiles with their GDAL leaders/trailers), offsets pinned in
#      scripts/tiles.tsv and re-derived from the header before use.
# Every range GET carries If-Match: <pinned ETag>, so a changed object fails
# (HTTP 412) instead of silently mixing versions.  Spans resume by appending
# the missing tail range.  Also fetches the AWS Open Data registry entry as
# licence evidence.  Finally validates everything (scripts/wcs1.py
# check-downloads) and records each span's sha256 in download_check.json.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="esa_worldcover_s1_2021_median_vv_gamma0_db_milli_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE_URL="https://esa-worldcover-s1.s3.eu-central-1.amazonaws.com/vvvhratio/2021"
REGISTRY_URL="https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/esa-worldcover-vito-composites.yaml"
UA="openzl-public-datasets-esa-worldcover-s1/1.0"
PY="$RECIPE_DIR/scripts/wcs1.py"
TILES="$RECIPE_DIR/scripts/tiles.tsv"
HEADER_BYTES=131072
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$DOWNLOAD_DIR/hdr" "$DOWNLOAD_DIR/span" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# 0. Licence evidence (small, refetched each run; content checked by wcs1.py).
curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --retry-all-errors \
  --connect-timeout 60 --max-time 120 --max-filesize 200000 --user-agent "$UA" \
  --output "$DOWNLOAD_DIR/esa-worldcover-vito-composites.yaml.part" "$REGISTRY_URL"
mv "$DOWNLOAD_DIR/esa-worldcover-vito-composites.yaml.part" "$DOWNLOAD_DIR/esa-worldcover-vito-composites.yaml"

# range_get URL ETAG FIRST LAST OUTPUT  (one bounded range GET, If-Match pinned ETag;
# --max-filesize refuses a response larger than the requested range)
range_get() {
  curl --fail --silent --show-error \
    --retry 10 --retry-delay 5 --retry-all-errors --connect-timeout 60 \
    --speed-limit 1024 --speed-time 120 \
    --header "If-Match: \"$2\"" --range "$3-$4" --max-filesize $(($4 - $3 + 1)) \
    --user-agent "$UA" \
    --output "$5" "$1" < /dev/null
}

tail -n +2 "$TILES" | while IFS=$'\t' read -r tile region size etag hsha sstart send sbytes ssha; do
  [ -n "$tile" ] || continue
  url="$BASE_URL/${tile:0:3}/ESA_WorldCover_10m_2021_v200_${tile}_S1VVVHratio.tif"
  hdr="$DOWNLOAD_DIR/hdr/$tile.hdr"
  span="$DOWNLOAD_DIR/span/$tile.ifd2"

  # 1. header
  if [ ! -f "$hdr" ] || [ "$(sha256sum "$hdr" | cut -d' ' -f1)" != "$hsha" ]; then
    rm -f "$hdr" "$hdr.part"
    range_get "$url" "$etag" 0 $((HEADER_BYTES - 1)) "$hdr.part"
    mv "$hdr.part" "$hdr"
  fi
  python3 -I -B "$PY" check-header --tile "$tile" --header "$hdr"

  # 2. IFD-2 span [sstart, send), resumable by appending the missing tail
  if [ -f "$span" ] && [ "$(stat -c %s "$span")" = "$sbytes" ]; then
    echo "cache_hit tile=$tile span_bytes=$sbytes"
    continue
  fi
  rm -f "$span"
  ok=0
  for attempt in 1 2 3 4 5 6 7 8; do
    have="$(stat -c %s "$span.part" 2>/dev/null || echo 0)"
    if [ "$have" -gt "$sbytes" ]; then
      echo "oversized partial for $tile; restarting"
      rm -f "$span.part"; have=0
    fi
    if [ "$have" -lt "$sbytes" ]; then
      echo "[$(date -Is)] fetch tile=$tile region=$region attempt=$attempt have=$have want=$sbytes"
      rm -f "$span.chunk"
      if range_get "$url" "$etag" $((sstart + have)) $((send - 1)) "$span.chunk"; then :; else
        echo "curl exited non-zero for $tile (attempt $attempt)"
      fi
      if [ -f "$span.chunk" ]; then
        cat "$span.chunk" >> "$span.part"
        rm -f "$span.chunk"
      fi
      have="$(stat -c %s "$span.part" 2>/dev/null || echo 0)"
    fi
    if [ "$have" = "$sbytes" ]; then
      mv "$span.part" "$span"
      echo "tile=$tile span ok bytes=$sbytes"
      ok=1
      break
    fi
    sleep 5
  done
  if [ "$ok" != "1" ]; then
    echo "FATAL: could not fetch IFD-2 span of $tile" >&2
    exit 1
  fi
done

# 3. Semantic validation of every header and span; records span sha256s.
python3 -I -B "$PY" check-downloads --data-root "$DATA_ROOT"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
