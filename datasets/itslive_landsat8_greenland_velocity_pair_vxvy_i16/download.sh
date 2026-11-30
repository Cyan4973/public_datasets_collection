#!/usr/bin/env bash
# Download the pinned ITS_LIVE v02 Landsat-8 image-pair granules (tile
# N60W050, 16-day L1TP T1 pairs) listed in scripts/granules.tsv from the
# public its-live-data S3 bucket.  Anonymous HTTPS only, resumable.  Every
# file must match its pinned size and S3 ETag (MD5, or MD5 of part MD5s for
# multipart uploads); the
# inventory itself is pinned by SHA-256 in scripts/itslive_pairs.py.  Finally
# every granule is decoded and its metadata / vx / vy grids are checked.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="itslive_landsat8_greenland_velocity_pair_vxvy_i16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE_URL="https://its-live-data.s3.amazonaws.com"
MAX_PASSES=6
UA="openzl-public-datasets-itslive/1.0"
PY="$RECIPE_DIR/scripts/itslive_pairs.py"

mkdir -p "$DOWNLOAD_DIR/nc" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# Liveness: one-byte range GET on the bucket README.
curl -fsSL --max-time 60 -r 0-0 -o /dev/null "$BASE_URL/README.html"

CONFIG="$DOWNLOAD_DIR/curl_nc.cfg"
done_ok=0
for pass in $(seq 1 "$MAX_PASSES"); do
  python3 "$PY" plan --downloads "$DOWNLOAD_DIR" --base-url "$BASE_URL" --config "$CONFIG"
  pending="$(grep -c '^url = ' "$CONFIG" || true)"
  if [ "$pending" = "0" ]; then
    echo "all granules present and valid after pass=$pass"
    done_ok=1
    break
  fi
  echo "[$(date -Is)] pass=$pass fetching=$pending"
  curl --fail --silent --show-error --location \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
    --continue-at - --parallel --parallel-max 6 \
    --user-agent "$UA" --config "$CONFIG" || echo "curl reported failures on pass=$pass; revalidating"
done
if [ "$done_ok" != "1" ]; then
  python3 "$PY" plan --downloads "$DOWNLOAD_DIR" --base-url "$BASE_URL" --config "$CONFIG"
  if [ "$(grep -c '^url = ' "$CONFIG" || true)" != "0" ]; then
    echo "FATAL: still incomplete after $MAX_PASSES passes" >&2
    exit 1
  fi
fi
rm -f "$CONFIG"

# Semantic check: every granule decodes to valid Landsat-8 16-day vx/vy grids.
python3 "$PY" check-downloads --downloads "$DOWNLOAD_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
