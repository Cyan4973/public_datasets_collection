#!/usr/bin/env bash
# Fetch only the pinned byte ranges of 48 Sentinel-5P TROPOMI L2__HCHO__
# (processor 02.04.01) granules from the public anonymous AWS Open Data
# bucket meeo-s5p (virtual-host style, unsigned HTTPS): for every granule the
# HDF5 metadata pages needed to reach
# PRODUCT/SUPPORT_DATA/DETAILED_RESULTS/processing_quality_flags and the 4
# stored chunks of that variable (scripts/ranges.tsv, SHA-256 pinned in
# scripts/s5p_pqf.py).  Whole ~750 MB files are never downloaded.  Every
# range is requested with `curl -r` and `If-Match` on the pinned S3 ETag and
# must match its pinned length and SHA-256; then every granule is re-parsed
# from the local ranges and must decode to a valid flag-word swath.  Also
# fetches the AWS Open Data registry entry and the Copernicus Sentinel data
# legal notice (license evidence).  Re-runs skip ranges that are already
# valid.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="meeo_s5p_tropomi_hcho_processing_quality_flag_word_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
REGISTRY_URL="https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/sentinel5p.yaml"
NOTICE_URL="https://sentinels.copernicus.eu/documents/247904/690755/Sentinel_Data_Legal_Notice"
MAX_PASSES=6
UA="openzl-public-datasets-s5p-hcho-pqf/1.0"  # same agent as CURL_BLOCK_OPTIONS
PY="$RECIPE_DIR/scripts/s5p_pqf.py"

mkdir -p "$DOWNLOAD_DIR/ranges" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

fetch_small() {  # url output
  rm -f "$2.part"
  curl --fail --silent --show-error --location \
    --retry 10 --retry-delay 5 --retry-all-errors --connect-timeout 60 --max-time 300 \
    --max-filesize 5000000 --user-agent "$UA" --output "$2.part" "$1"
  mv "$2.part" "$2"
}

# 1. License evidence (small; refetched every run, checked in step 3).
fetch_small "$REGISTRY_URL" "$DOWNLOAD_DIR/sentinel5p.yaml"
fetch_small "$NOTICE_URL" "$DOWNLOAD_DIR/Sentinel_Data_Legal_Notice.pdf"

# 2. Pinned byte ranges (~0.5 MB per granule), validated by length +
#    SHA-256 between passes; invalid or missing ranges are refetched.
CONFIG="$DOWNLOAD_DIR/curl_ranges.cfg"
done_ok=0
for pass in $(seq 1 "$MAX_PASSES"); do
  python3 "$PY" plan --downloads "$DOWNLOAD_DIR" --config "$CONFIG"
  pending="$(grep -c '^url = ' "$CONFIG" || true)"
  if [ "$pending" = "0" ]; then
    echo "all ranges present and valid after pass=$pass"
    done_ok=1
    break
  fi
  echo "[$(date -Is)] pass=$pass fetching=$pending ranges"
  # Each config block carries its own url, output, range, If-Match header and
  # --fail/--retry/--speed-limit options (see CURL_BLOCK_OPTIONS).
  curl --parallel --parallel-max 6 --config "$CONFIG" \
    || echo "curl reported failures on pass=$pass; revalidating"
done
if [ "$done_ok" != "1" ]; then
  python3 "$PY" plan --downloads "$DOWNLOAD_DIR" --config "$CONFIG"
  if [ "$(grep -c '^url = ' "$CONFIG" || true)" != "0" ]; then
    echo "FATAL: still incomplete after $MAX_PASSES passes" >&2
    exit 1
  fi
fi
rm -f "$CONFIG"

# 3. Semantic check: license statement present, legal notice is a PDF, and
#    every granule parses from its local ranges alone (HDF5 metadata
#    checksums, processor_version 02.04.01, granule id, flag table, uint32
#    type, shuffle+deflate filters, chunk coverage) and passes the content
#    rule.
python3 "$PY" check-downloads --downloads "$DOWNLOAD_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
