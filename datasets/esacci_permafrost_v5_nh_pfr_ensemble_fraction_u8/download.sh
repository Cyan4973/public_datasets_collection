#!/usr/bin/env bash
# Download the four pinned ESA Permafrost_cci v5.0 Northern-Hemisphere annual
# permafrost-extent NetCDF4 files (MODIS-LST-forced CryoGrid years 2003, 2010,
# 2016, 2023; about 12.3 MB each) from the public CEDA archive, plus the
# dataset's 00README licence pointer and the ESA CCI Permafrost terms PDF.
# Anonymous HTTPS only.  Every .nc file must match its pinned size and MD5,
# start with the HDF5 signature, and decode to a valid PFR grid; the licence
# artefacts must match their pinned SHA-256.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="esacci_permafrost_v5_nh_pfr_ensemble_fraction_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE_URL="https://dap.ceda.ac.uk/neodc/esacci/permafrost/data/permafrost_extent/L4/area4/pp/v05.0/northern_hemisphere"
README_URL="$BASE_URL/00README_catalogue_and_licence.txt"
TERMS_URL="https://artefacts.ceda.ac.uk/licences/specific_licences/esacci_permafrost_terms_and_conditions.pdf"
MAX_PASSES=6
UA="openzl-public-datasets-esacci-permafrost/1.0"
PY="$RECIPE_DIR/scripts/pfr.py"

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
small_get "$TERMS_URL" "$DOWNLOAD_DIR/esacci_permafrost_terms_and_conditions.pdf" 5000000

# 2. The four annual files: resumable .part transfers bounded by stall
#    detection (no --max-time), promoted only after size + HDF5 signature +
#    MD5 match.  Re-runs skip files that are already valid.
for year in $(python3 "$PY" years); do
  name="ESACCI-PERMAFROST-L4-PFR-MODISLST_CRYOGRID-AREA4_PP-${year}-fv05.0.nc"
  final="$DOWNLOAD_DIR/nc/$name"
  ok=0
  for pass in $(seq 1 "$MAX_PASSES"); do
    if python3 "$PY" file-ok --downloads "$DOWNLOAD_DIR" --year "$year"; then
      echo "valid year=$year file=$name"
      ok=1
      break
    fi
    rm -f "$final"
    echo "[$(date -Is)] fetch year=$year pass=$pass"
    curl --fail --silent --show-error --location \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
      --continue-at - --user-agent "$UA" \
      --output "$final.part" "$BASE_URL/$year/$name" || echo "curl reported a failure for year=$year pass=$pass; revalidating"
    python3 "$PY" promote --downloads "$DOWNLOAD_DIR" --year "$year" || echo "promote failed for year=$year pass=$pass"
  done
  if [ "$ok" != "1" ]; then
    echo "FATAL: year=$year still invalid after $MAX_PASSES passes" >&2
    exit 1
  fi
done

# 3. Semantic check: licence artefacts unchanged and every file decodes to a
#    valid PFR grid (codes 0..100 + fill 255, lattice-dominated, 216 chunks).
python3 "$PY" check-downloads --downloads "$DOWNLOAD_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
