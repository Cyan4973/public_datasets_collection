#!/usr/bin/env bash
# Download the 48 pinned NOAA/NESDIS STAR GOES-R ABI flood detection daily
# composite GeoTIFFs (ABI-Flood-DCOM v1r1; 12 dates x 4 AOIs) from the public
# NOAA Open Data Dissemination S3 buckets noaa-goes18 (AOI001) and noaa-goes19
# (AOI002-004).  Anonymous HTTPS only.  Every file must match the size and
# MD5 (single-part S3 ETag) pinned in scripts/inventory.tsv, whose SHA-256 and
# byte total (603,701,268 bytes) are pinned in scripts/flood.py, and must
# decode to a valid WaterDetection raster (TIFF layout, AOI grid, GDAL
# metadata, documented code set).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="noaa_goes_abi_flood_dcom_water_detection_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE18="https://noaa-goes18.s3.amazonaws.com"
BASE19="https://noaa-goes19.s3.amazonaws.com"
MAX_PASSES=6
UA="openzl-public-datasets-noaa-goes-abi-flood/1.0"
PY="$RECIPE_DIR/scripts/flood.py"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$PY" selftest

# Liveness: one-byte range GET of the first pinned object in each bucket.
for base_aoi in "$BASE18 AOI001" "$BASE19 AOI002"; do
  base="${base_aoi% *}"; aoi="${base_aoi#* }"
  key="$(awk -F'\t' -v a="$aoi" 'NR>1 && $2==a {print $4; exit}' "$RECIPE_DIR/scripts/inventory.tsv")"
  code="$(curl -sS -L -o /dev/null -w '%{http_code}' -r 0-0 --retry 5 --retry-delay 5 \
    --connect-timeout 30 --max-time 120 --user-agent "$UA" "$base/$key" || true)"
  if [ "$code" != "206" ] && [ "$code" != "200" ]; then
    echo "FATAL: liveness probe of $base/$key returned HTTP $code" >&2
    exit 1
  fi
done

CONFIG="$DOWNLOAD_DIR/curl_tif.cfg"
done_ok=0
for pass in $(seq 1 "$MAX_PASSES"); do
  python3 -I "$PY" plan --downloads "$DOWNLOAD_DIR" --base-url-18 "$BASE18" \
    --base-url-19 "$BASE19" --config "$CONFIG"
  pending="$(grep -c '^url = ' "$CONFIG" || true)"
  if [ "$pending" = "0" ]; then
    echo "all files present and valid after pass=$pass"
    done_ok=1
    break
  fi
  echo "[$(date -Is)] pass=$pass fetching=$pending"
  curl --fail --silent --show-error --location \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
    --continue-at - --parallel --parallel-max 4 \
    --user-agent "$UA" --config "$CONFIG" || echo "curl reported failures on pass=$pass; revalidating"
done
if [ "$done_ok" != "1" ]; then
  echo "FATAL: still incomplete after $MAX_PASSES passes" >&2
  exit 1
fi
rm -f "$CONFIG"

# Semantic check: every file decodes to a valid WaterDetection raster.
python3 -I "$PY" check-downloads --downloads "$DOWNLOAD_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
