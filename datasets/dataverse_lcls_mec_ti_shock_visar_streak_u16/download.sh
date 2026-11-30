#!/usr/bin/env bash
# Download the 68 pinned line-VISAR streak TIFFs of Harvard Dataverse
# doi:10.7910/DVN/EDIFTX (version 1.0, CC0) and validate size, MD5 and TIFF layout.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dataverse_lcls_mec_ti_shock_visar_streak_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
TOOL="$RECIPE_DIR/scripts/visar_tiff.py"
VERSION_URL="https://dataverse.harvard.edu/api/datasets/:persistentId/versions/1.0?persistentId=doi:10.7910/DVN/EDIFTX"
ACCESS_BASE="https://dataverse.harvard.edu/api/access/datafile"
UA="openzl-public-datasets-lcls-visar/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$TOOL" selftest

meta="$DOWNLOAD_DIR/dataset_version_1.0.json"
if [ ! -s "$meta" ] || [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 180 --max-filesize 5000000 --user-agent "$UA" \
    --output "$meta.part" "$VERSION_URL"
  mv "$meta.part" "$meta"
fi
python3 -I "$TOOL" check-metadata "$meta" "$SOURCES"

fetched=0
cached=0
while IFS=$'\t' read -r -u 3 run leg role dir filename file_id size md5; do
  dest_dir="$DOWNLOAD_DIR/$dir"
  dest="$dest_dir/$filename"
  mkdir -p "$dest_dir"
  if [ -s "$dest" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ] \
     && [ "$(stat -c %s "$dest")" = "$size" ] \
     && [ "$(md5sum "$dest" | cut -d' ' -f1)" = "$md5" ]; then
    cached=$((cached + 1))
    continue
  fi
  rm -f "$dest"
  ok=0
  for attempt in 1 2 3; do
    # Each call re-resolves the 303 redirect to a fresh presigned S3 URL;
    # -C - resumes a partial .part file from a previous attempt or run.
    if [ -f "$dest.part" ] && [ "$(stat -c %s "$dest.part")" -ge "$size" ]; then
      rm -f "$dest.part"
    fi
    curl --fail --silent --show-error --location -C - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
      --output "$dest.part" "$ACCESS_BASE/$file_id" || true
    if [ -f "$dest.part" ] && [ "$(stat -c %s "$dest.part")" = "$size" ]; then
      if [ "$(md5sum "$dest.part" | cut -d' ' -f1)" = "$md5" ]; then
        ok=1
        break
      fi
      echo "MD5 mismatch for $filename (attempt $attempt); refetching" >&2
      rm -f "$dest.part"
    fi
  done
  if [ "$ok" != "1" ]; then
    echo "FATAL: could not fetch $filename (file id $file_id) with size $size and MD5 $md5" >&2
    exit 1
  fi
  python3 -I "$TOOL" check-tiff "$dest.part"
  mv "$dest.part" "$dest"
  fetched=$((fetched + 1))
  echo "fetched run=$run leg=$leg role=$role file_id=$file_id bytes=$size md5=$md5"
done 3< <(tail -n +2 "$SOURCES")
echo "fetch_pass fetched=$fetched cached=$cached"

# Final pass: every pinned file present, correct size, MD5 and TIFF layout.
count=0
while IFS=$'\t' read -r -u 3 run leg role dir filename file_id size md5; do
  dest="$DOWNLOAD_DIR/$dir/$filename"
  [ "$(stat -c %s "$dest")" = "$size" ] || { echo "FATAL: size mismatch $dest" >&2; exit 1; }
  [ "$(md5sum "$dest" | cut -d' ' -f1)" = "$md5" ] || { echo "FATAL: MD5 mismatch $dest" >&2; exit 1; }
  python3 -I "$TOOL" check-tiff "$dest" > /dev/null
  count=$((count + 1))
done 3< <(tail -n +2 "$SOURCES")
[ "$count" = "68" ] || { echo "FATAL: expected 68 files, checked $count" >&2; exit 1; }

echo "download_summary files=$count bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
