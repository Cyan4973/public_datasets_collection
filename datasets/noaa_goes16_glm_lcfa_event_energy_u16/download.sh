#!/usr/bin/env bash
# Download the 4,319 pinned GOES-16 GLM L2 LCFA NetCDF4 files of one
# contiguous 24-hour window (file starts 2024-05-19 17:00:00 UTC .. 2024-05-20
# 16:59:40 UTC; one 20-s slot is absent upstream) from the public NOAA Open
# Data Dissemination S3 bucket noaa-goes16.  Anonymous HTTPS only.  Every file
# must match the size and MD5 (single-part S3 ETag) pinned in
# scripts/inventory.tsv, whose SHA-256 is pinned in scripts/glm_energy.py, and
# must decode to a valid event_energy vector with the pinned packing.
# Whole files are fetched (~495 KB average, 2,137,521,948 bytes in total).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="noaa_goes16_glm_lcfa_event_energy_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE_URL="https://noaa-goes16.s3.amazonaws.com"
MAX_PASSES=6
UA="openzl-public-datasets-noaa-goes16-glm/1.0"
PY="$RECIPE_DIR/scripts/glm_energy.py"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# Liveness: one-byte range GET of the first pinned object.
first_key="$(awk -F'\t' 'NR==2 {print $2}' "$RECIPE_DIR/scripts/inventory.tsv")"
code="$(curl -sS -L -o /dev/null -w '%{http_code}' -r 0-0 --retry 5 --retry-delay 5 \
  --connect-timeout 30 --max-time 120 --user-agent "$UA" "$BASE_URL/$first_key" || true)"
if [ "$code" != "206" ] && [ "$code" != "200" ]; then
  echo "FATAL: liveness probe of $BASE_URL/$first_key returned HTTP $code" >&2
  exit 1
fi

CONFIG="$DOWNLOAD_DIR/curl_nc.cfg"
done_ok=0
for pass in $(seq 1 "$MAX_PASSES"); do
  python3 "$PY" plan --downloads "$DOWNLOAD_DIR" --base-url "$BASE_URL" --config "$CONFIG"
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
    --continue-at - --parallel --parallel-max 8 \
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

# Semantic check: every file decodes (HDF5 checksums, layout, packing
# attributes, event_count cross-check) to a valid event_energy vector.
python3 "$PY" check-downloads --downloads "$DOWNLOAD_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
