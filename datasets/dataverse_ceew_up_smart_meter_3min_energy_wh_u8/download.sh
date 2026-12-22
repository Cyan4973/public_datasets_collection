#!/usr/bin/env bash
# Fetch the six per-district-year 3-minute smart-meter CSVs of the CEEW
# "What Smart Meters Can Tell Us" dataset (Harvard Dataverse
# doi:10.7910/DVN/GOCHJH, version 2.0, CC0 1.0), plus the dataset JSON and
# the ReadMe. About 1.04 GB in total.
#
# Four files are plain CSV uploads. Two (Bareilly 2019, Mathura 2021) were
# ingested as .tab, so they are fetched with ?format=original, which serves
# the uploaded CSV. Each file is pinned to its Dataverse size (filesize, or
# originalFileSize for the two .tab files) and MD5. Dataverse redirects every
# access URL to a presigned S3 URL (HEAD returns 403 there), so GET with -L.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dataverse_ceew_up_smart_meter_3min_energy_wh_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
TOOL="$RECIPE_DIR/scripts/ceew_meter.py"
META_URL="https://dataverse.harvard.edu/api/datasets/:persistentId/?persistentId=doi:10.7910/DVN/GOCHJH"
ACCESS_BASE="https://dataverse.harvard.edu/api/access/datafile"
README_ID="5425483"
README_MD5="ae3ed7fc5f4cc7c8c8617af6e45d7a43"
UA="openzl-public-datasets-ceew-smart-meter/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$TOOL" selftest

small_get() {  # url out max_bytes
  curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --retry-all-errors \
    --max-time 300 --max-filesize "$3" --user-agent "$UA" --output "$2.part" "$1"
  mv "$2.part" "$2"
}

# 1. Dataset metadata: version 2.0 RELEASED, CC0 1.0, pinned labels/sizes/MD5s.
meta="$DOWNLOAD_DIR/dataset.json"
small_get "$META_URL" "$meta" 2000000
python3 -I "$TOOL" check-metadata "$meta" "$SOURCES"

# 2. ReadMe (provenance, 4,436 bytes).
readme="$DOWNLOAD_DIR/CEEW_ReadMe.txt"
small_get "$ACCESS_BASE/$README_ID" "$readme" 100000
got="$(md5sum "$readme" | cut -d' ' -f1)"
[ "$got" = "$README_MD5" ] || { echo "FATAL: ReadMe md5 $got != $README_MD5" >&2; exit 1; }

# 3. The six district-year CSVs (resumable).
fetched=0
cached=0
while IFS=$'\t' read -r -u 3 file_id local_name label district year access size md5; do
  out="$DOWNLOAD_DIR/$local_name"
  if [ -f "$out" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ] \
     && python3 -I "$TOOL" check-file "$out" "$file_id" "$SOURCES"; then
    echo "cached $local_name"
    cached=$((cached + 1))
    continue
  fi
  rm -f "$out"
  url="$ACCESS_BASE/$file_id"
  [ "$access" = "original" ] && url="$url?format=original"
  ok=0
  for attempt in 1 2 3 4 5 6; do
    have=0
    [ -f "$out.part" ] && have="$(stat -c %s "$out.part")"
    if [ "$have" -gt "$size" ]; then
      echo "WARN: $local_name.part larger than pinned size; restarting" >&2
      rm -f "$out.part"; have=0
    fi
    if [ "$have" -lt "$size" ]; then
      # A fresh presigned S3 URL is issued on each request; -C - resumes
      # the .part file with a Range request against it.
      curl --fail --silent --show-error --location -C - \
        --retry 10 --retry-delay 5 --speed-limit 1024 --speed-time 120 \
        --max-filesize $((size + 1000000)) --user-agent "$UA" \
        --output "$out.part" "$url" \
        || { echo "WARN: $local_name transfer interrupted (attempt $attempt)" >&2; sleep 20; continue; }
    fi
    if python3 -I "$TOOL" check-file "$out.part" "$file_id" "$SOURCES"; then
      mv "$out.part" "$out"
      ok=1
      break
    fi
    echo "WARN: $local_name failed validation (attempt $attempt); restarting from zero" >&2
    rm -f "$out.part"
    sleep 20
  done
  [ "$ok" = 1 ] || { echo "FATAL: $local_name ($label, file $file_id) not fetched with pinned size/md5" >&2; exit 1; }
  echo "fetched $local_name ($label) bytes=$(stat -c %s "$out")"
  fetched=$((fetched + 1))
done 3< <(tail -n +2 "$SOURCES")

count="$(find "$DOWNLOAD_DIR" -maxdepth 1 -name '*_20[12][0-9].csv' | wc -l)"
[ "$count" = "6" ] || { echo "FATAL: expected 6 CSVs, found $count" >&2; exit 1; }
echo "download_summary files=$count fetched=$fetched cached=$cached bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
