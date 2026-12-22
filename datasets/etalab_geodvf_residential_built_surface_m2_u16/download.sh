#!/usr/bin/env bash
# Download the 485 per-département geo-DVF CSV files of the pinned Etalab
# delivery 2025-12 (DGFiP April 2026 release), years 2021-2025:
#   https://files.data.gouv.fr/geo-dvf/2025-12/csv/<YEAR>/departements/<DEP>.csv.gz
# (302 -> geo-dvf.s3.sbg.io.cloud.ovh.net), plus the data.gouv.fr dataset API
# record (licence evidence) and the five yearly directory listings.
#
# - Never uses the rolling 'latest' folder.  The API record must still declare
#   "license": "lov2" (Licence Ouverte v2.0), otherwise the run aborts.
# - The live directory listing of each year is re-fetched and must list exactly
#   the départements and sizes pinned in sources.tsv (discovered with
#   discover.sh; 97 per year, DVF has no 57/67/68/976).
# - Each file is fetched with curl -fL -C - (resumable, stall-based abort, no
#   --max-time) into <file>.part and must match the pinned size and MD5 (the
#   S3 ETag recorded by discover.sh), decompress to the pinned 40-column
#   geo-DVF header and start with a row of its département; only then is it
#   renamed.  Re-runs skip files that already validate.
# - sizes and sha256 of every file go to downloads/<id>/SHA256SUMS and
#   downloads/<id>/sizes.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="etalab_geodvf_residential_built_surface_m2_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
TOOL="$RECIPE_DIR/scripts/geodvf.py"
SOURCES="$RECIPE_DIR/sources.tsv"
API_URL="https://www.data.gouv.fr/api/1/datasets/demandes-de-valeurs-foncieres-geolocalisees/"
LIST_BASE="https://files.data.gouv.fr/geo-dvf/2025-12/csv"
UA="openzl-public-datasets-geodvf/1.0"

mkdir -p "$DOWNLOAD_DIR/listings" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# 1. Dataset API record: licence evidence.
curl --fail --silent --show-error --location --retry 5 --retry-delay 10 --max-time 120 \
  --max-filesize 5000000 --user-agent "$UA" --output "$DOWNLOAD_DIR/dataset_api.json.part" "$API_URL"
python3 -I "$TOOL" check-api --api "$DOWNLOAD_DIR/dataset_api.json.part"
mv "$DOWNLOAD_DIR/dataset_api.json.part" "$DOWNLOAD_DIR/dataset_api.json"

# 2. Yearly directory listings: département discovery must match the pins.
for y in 2021 2022 2023 2024 2025; do
  curl --fail --silent --show-error --location --retry 5 --retry-delay 10 --max-time 120 \
    --max-filesize 2000000 --user-agent "$UA" --output "$DOWNLOAD_DIR/listings/list_$y.html" \
    "$LIST_BASE/$y/departements/"
done
python3 -I "$TOOL" check-listings --listing-dir "$DOWNLOAD_DIR/listings" --sources "$SOURCES"

# 3. Département files.
n=0
fetched=0
while IFS=$'\t' read -r -u 3 year dep url size md5; do
  [ "$year" = "year" ] && continue
  [ -n "$url" ] || continue
  n=$((n + 1))
  mkdir -p "$DOWNLOAD_DIR/$year"
  final="$DOWNLOAD_DIR/$year/$dep.csv.gz"
  part="$final.part"
  if [ -f "$final" ]; then
    if python3 -I "$TOOL" validate --file "$final" --size "$size" --md5 "$md5" --dep "$dep"; then
      continue
    fi
    echo "cached $year/$dep failed validation; re-fetching"
    rm -f "$final"
  fi
  ok=0
  for attempt in 1 2 3 4 5; do
    if [ -f "$part" ] && [ "$(stat -c %s "$part")" -ge "$size" ]; then
      rm -f "$part"
    fi
    if curl --fail --silent --show-error --location --continue-at - --retry 10 --retry-delay 5 \
        --retry-connrefused --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
        --output "$part" "$url"; then
      if python3 -I "$TOOL" validate --file "$part" --size "$size" --md5 "$md5" --dep "$dep"; then
        mv "$part" "$final"
        ok=1
        break
      fi
      echo "downloaded $year/$dep does not match the pin; discarding"
      rm -f "$part"
    fi
    echo "attempt $attempt failed for $year/$dep; sleeping"
    sleep $((attempt * 15))
  done
  if [ "$ok" -ne 1 ]; then
    echo "FATAL: could not fetch a valid $url" >&2
    exit 1
  fi
  fetched=$((fetched + 1))
  if [ $((fetched % 50)) -eq 0 ]; then
    echo "[$(date -Is)] fetched $fetched files (at $n/485: $year/$dep)"
  fi
done 3< "$SOURCES"

if [ "$n" -ne 485 ]; then
  echo "FATAL: expected 485 pinned files, sources.tsv lists $n" >&2
  exit 1
fi
count="$(find "$DOWNLOAD_DIR" -mindepth 2 -maxdepth 2 -type f -name '*.csv.gz' | wc -l)"
if [ "$count" -ne 485 ]; then
  echo "FATAL: expected 485 files under $DOWNLOAD_DIR/<year>/, found $count" >&2
  exit 1
fi
( cd "$DOWNLOAD_DIR" && find . -mindepth 2 -maxdepth 2 -type f -name '*.csv.gz' -printf '%P\n' | LC_ALL=C sort | xargs sha256sum > SHA256SUMS )
( cd "$DOWNLOAD_DIR" && find . -mindepth 2 -maxdepth 2 -type f -name '*.csv.gz' -printf '%P\t%s\n' | LC_ALL=C sort > sizes.tsv )
echo "files=$count fetched_this_run=$fetched total_bytes=$(awk -F'\t' '{s+=$2} END{print s}' "$DOWNLOAD_DIR/sizes.tsv")"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
