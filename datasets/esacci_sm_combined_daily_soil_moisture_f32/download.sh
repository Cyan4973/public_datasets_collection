#!/usr/bin/env bash
# Download the 366 pinned ESA CCI Soil Moisture v09.2 COMBINED daily NetCDF4
# files of calendar year 2020 from the public CEDA archive (dap.ceda.ac.uk),
# plus the dataset's 00README licence pointer and the ESA CCI SM terms PDF.
# Anonymous HTTPS only.  Every .nc file must match the size and MD5 pinned in
# scripts/inventory.tsv (whose SHA-256 is pinned in scripts/esacci_sm.py) and
# must decode to a valid sm grid; the licence artefacts must match their
# pinned SHA-256.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="esacci_sm_combined_daily_soil_moisture_f32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE_URL="https://dap.ceda.ac.uk/neodc/esacci/soil_moisture/data/daily_files/COMBINED/v09.2/2020"
README_URL="https://dap.ceda.ac.uk/neodc/esacci/soil_moisture/data/daily_files/COMBINED/v09.2/00README_catalogue_and_licence.txt"
TERMS_URL="https://artefacts.ceda.ac.uk/licences/specific_licences/esacci_soilmoisture_terms_and_conditions_v2.pdf"
MAX_PASSES=6
UA="openzl-public-datasets-esacci-sm/1.0"
PY="$RECIPE_DIR/scripts/esacci_sm.py"

mkdir -p "$DOWNLOAD_DIR/nc" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

small_get() {  # small_get URL OUTPUT MAXBYTES
  rm -f "$2.part"
  curl --fail --silent --show-error --location \
    --retry 10 --retry-delay 5 --retry-all-errors --connect-timeout 60 --max-time 300 \
    --max-filesize "$3" --user-agent "$UA" --output "$2.part" "$1"
  mv "$2.part" "$2"
}

# 1. Licence artefacts (small; refetched every run, checked in step 3).
small_get "$README_URL" "$DOWNLOAD_DIR/00README_catalogue_and_licence.txt" 100000
small_get "$TERMS_URL" "$DOWNLOAD_DIR/esacci_soilmoisture_terms_and_conditions_v2.pdf" 2000000

# 2. The 366 daily files: resumable .part transfers, validated by size + MD5
#    between passes; re-runs skip files that are already valid.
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
    --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
    --continue-at - --parallel --parallel-max 4 \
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

# 3. Semantic check: licence artefacts unchanged and every file decodes to a
#    valid COMBINED v09.2 sm grid with >= 1,000 valid cells in [0, 1].
python3 "$PY" check-downloads --downloads "$DOWNLOAD_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
