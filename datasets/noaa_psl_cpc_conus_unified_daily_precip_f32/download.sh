#!/usr/bin/env bash
# Download the ten pinned NOAA PSL CPC Unified Gauge-Based Analysis of Daily
# Precipitation over CONUS V1.0 retrospective yearly NetCDF4 files
# (precip.V1.0.1997.nc .. precip.V1.0.2006.nc, ~107 MB total) plus the PSL
# disclaimer page (public-domain statement).  Anonymous HTTPS only.  Never
# touches RT/ (real-time version) or the 0.5-degree global product.
#
# Every file is HEAD-checked against its pinned Content-Length, ETag and
# Last-Modified before transfer (upstream drift is fatal), fetched resumably
# into a .part file, checked for size / HDF5 signature / pinned sha256
# (sha256 pinned 2026-12-15), then fully decoded: every day must give a valid 120x300 float32
# grid (see scripts/cpc_precip.py check-downloads).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="noaa_psl_cpc_conus_unified_daily_precip_f32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE_URL="https://downloads.psl.noaa.gov/Datasets/cpc_us_precip"
DISCLAIMER_URL="https://psl.noaa.gov/disclaimer/"
UA="openzl-public-datasets-cpc-conus-precip/1.0"
PY="$RECIPE_DIR/scripts/cpc_precip.py"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# 1. Licence evidence: PSL disclaimer (refetched each run, checked in step 3).
rm -f "$DOWNLOAD_DIR/psl_disclaimer.html.part"
curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --retry-all-errors \
  --connect-timeout 60 --max-time 120 --max-filesize 2000000 --user-agent "$UA" \
  --output "$DOWNLOAD_DIR/psl_disclaimer.html.part" "$DISCLAIMER_URL"
mv "$DOWNLOAD_DIR/psl_disclaimer.html.part" "$DOWNLOAD_DIR/psl_disclaimer.html"

# 2. The ten yearly files.
for year in $(python3 "$PY" years); do
  name="precip.V1.0.$year.nc"
  final="$DOWNLOAD_DIR/$name"
  part="$final.part"
  if [ -f "$final" ] && python3 "$PY" check-file --year "$year" --path "$final"; then
    continue
  fi
  rm -f "$final"
  headers="$DOWNLOAD_DIR/$name.head"
  curl --fail --silent --show-error --location --head --retry 5 --retry-delay 5 --retry-all-errors \
    --connect-timeout 60 --max-time 120 --user-agent "$UA" --dump-header "$headers" \
    --output /dev/null "$BASE_URL/$name"
  python3 "$PY" check-head --year "$year" --headers "$headers"
  rm -f "$headers"
  want="$(python3 "$PY" size --year "$year")"
  have=0
  [ -f "$part" ] && have="$(stat -c %s "$part")"
  if [ "$have" -gt "$want" ]; then
    echo "discarding oversized partial $part ($have > $want)"
    rm -f "$part"
    have=0
  fi
  if [ "$have" -lt "$want" ]; then
    echo "[$(date -Is)] fetching $name (have=$have want=$want)"
    curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors \
      --connect-timeout 60 --speed-limit 1024 --speed-time 120 --continue-at - \
      --user-agent "$UA" --output "$part" "$BASE_URL/$name"
  fi
  if ! python3 "$PY" check-file --year "$year" --path "$part"; then
    rm -f "$part"
    echo "FATAL: $name failed validation; partial removed, re-run to refetch" >&2
    exit 1
  fi
  mv "$part" "$final"
done

# 3. Semantic check: licence statement present; every file decodes to valid
#    daily grids (records observed sha256 to sha256.observed.tsv).
python3 "$PY" check-downloads --downloads "$DOWNLOAD_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
