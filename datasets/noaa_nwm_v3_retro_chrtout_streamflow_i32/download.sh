#!/usr/bin/env bash
# Download the 40 pinned NOAA NWM v3.0 CONUS retrospective hourly
# CHRTOUT_DOMAIN1 NetCDF4 files (scripts/inventory.tsv, SHA-256 pinned in
# scripts/nwm_chrtout.py) from the public, anonymous (no account needed) S3
# bucket noaa-nwm-retrospective-3-0-pds, plus the AWS Open Data registry entry
# that carries the license statement.  Every file must match its pinned size
# and S3 ETag (MD5 of the 8 MiB part MD5s) and must decode to a valid
# streamflow snapshot.  Resumable (.part files, curl -C -); re-runs skip files
# that are already valid.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="noaa_nwm_v3_retro_chrtout_streamflow_i32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
REGISTRY_URL="https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/nwm-archive.yaml"
MAX_PASSES=6
UA="openzl-public-datasets-nwm-chrtout/1.0"
PY="$RECIPE_DIR/scripts/nwm_chrtout.py"

mkdir -p "$DOWNLOAD_DIR/chrtout" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# 1. License evidence (small; refetched every run, checked in step 3).
rm -f "$DOWNLOAD_DIR/nwm-archive.yaml.part"
curl --fail --silent --show-error --location \
  --retry 10 --retry-delay 5 --retry-all-errors --connect-timeout 60 --max-time 300 \
  --max-filesize 1000000 --user-agent "$UA" \
  --output "$DOWNLOAD_DIR/nwm-archive.yaml.part" "$REGISTRY_URL"
mv "$DOWNLOAD_DIR/nwm-archive.yaml.part" "$DOWNLOAD_DIR/nwm-archive.yaml"

# 2. The 40 hourly files (~44-50 MB each): resumable .part transfers,
#    validated by size + S3 ETag between passes.
CONFIG="$DOWNLOAD_DIR/curl_chrtout.cfg"
done_ok=0
for pass in $(seq 1 "$MAX_PASSES"); do
  python3 "$PY" plan --downloads "$DOWNLOAD_DIR" --config "$CONFIG"
  pending="$(grep -c '^url = ' "$CONFIG" || true)"
  if [ "$pending" = "0" ]; then
    echo "all files present and valid after pass=$pass"
    done_ok=1
    break
  fi
  echo "[$(date -Is)] pass=$pass fetching=$pending"
  curl --fail --silent --show-error --location \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
    --continue-at - --parallel --parallel-max 4 \
    --user-agent "$UA" --config "$CONFIG" || echo "curl reported failures on pass=$pass; revalidating"
done
if [ "$done_ok" != "1" ]; then
  python3 "$PY" plan --downloads "$DOWNLOAD_DIR" --config "$CONFIG"
  if [ "$(grep -c '^url = ' "$CONFIG" || true)" != "0" ]; then
    echo "FATAL: still incomplete after $MAX_PASSES passes" >&2
    exit 1
  fi
fi
rm -f "$CONFIG"

# 3. Semantic check: license statement present and every file decodes to a
#    CONUS streamflow snapshot (pinned reach list, pinned fill mask, values in
#    [0, 2e8] with at most 0.1% above the nominal valid_range max 5e6, not
#    degenerate).
python3 "$PY" check-downloads --downloads "$DOWNLOAD_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
