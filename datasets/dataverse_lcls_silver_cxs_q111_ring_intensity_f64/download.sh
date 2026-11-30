#!/usr/bin/env bash
# Download the 11 pinned q111 HDF5 files (plus the deposit README) of Harvard
# Dataverse doi:10.7910/DVN/23244 version 2.0 (CC0 1.0) and validate the
# license metadata, size, MD5 and HDF5 layout of every file.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dataverse_lcls_silver_cxs_q111_ring_intensity_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
TOOL="$RECIPE_DIR/scripts/cxs_h5.py"
VERSION_URL="https://dataverse.harvard.edu/api/datasets/:persistentId/versions/2.0?persistentId=doi:10.7910/DVN/23244"
ACCESS_BASE="https://dataverse.harvard.edu/api/access/datafile"
README_ID="2457902"
README_SIZE="883"
README_MD5="23f408a5f8892854a904cc4d4126874c"
UA="openzl-public-datasets-lcls-cxs/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$TOOL" selftest

meta="$DOWNLOAD_DIR/dataset_version_2.0.json"
if [ ! -s "$meta" ] || [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 180 --max-filesize 5000000 --user-agent "$UA" \
    --output "$meta.part" "$VERSION_URL"
  mv "$meta.part" "$meta"
fi
python3 -I "$TOOL" check-metadata "$meta" "$SOURCES"

# fetch_one <file_id> <dest> <size> <md5>: resumable fetch through the access
# API; each attempt re-resolves the redirect to a fresh presigned S3 URL.
fetch_one() {
  local file_id="$1" dest="$2" size="$3" md5="$4" attempt
  if [ -s "$dest" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ] \
     && [ "$(stat -c %s "$dest")" = "$size" ] \
     && [ "$(md5sum "$dest" | cut -d' ' -f1)" = "$md5" ]; then
    return 2
  fi
  rm -f "$dest"
  for attempt in 1 2 3; do
    if [ -f "$dest.part" ] && [ "$(stat -c %s "$dest.part")" -ge "$size" ]; then
      if [ "$(stat -c %s "$dest.part")" = "$size" ] && [ "$(md5sum "$dest.part" | cut -d' ' -f1)" = "$md5" ]; then
        return 0
      fi
      rm -f "$dest.part"
    fi
    curl --fail --silent --show-error --location -C - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
      --output "$dest.part" "$ACCESS_BASE/$file_id" || true
    if [ -f "$dest.part" ] && [ "$(stat -c %s "$dest.part")" = "$size" ]; then
      if [ "$(md5sum "$dest.part" | cut -d' ' -f1)" = "$md5" ]; then
        return 0
      fi
      echo "MD5 mismatch for file id $file_id (attempt $attempt); refetching" >&2
      rm -f "$dest.part"
    fi
  done
  echo "FATAL: could not fetch file id $file_id with size $size and MD5 $md5" >&2
  exit 1
}

rc=0; fetch_one "$README_ID" "$DOWNLOAD_DIR/README" "$README_SIZE" "$README_MD5" || rc=$?
if [ "$rc" = "0" ]; then mv "$DOWNLOAD_DIR/README.part" "$DOWNLOAD_DIR/README"; fi
grep -q 'num_phi = 4320' "$DOWNLOAD_DIR/README" || { echo "FATAL: README does not document num_phi = 4320" >&2; exit 1; }

fetched=0
cached=0
while IFS=$'\t' read -r -u 3 shot_start shot_end rows filename file_id size md5; do
  dest="$DOWNLOAD_DIR/$filename"
  rc=0; fetch_one "$file_id" "$dest" "$size" "$md5" || rc=$?
  if [ "$rc" = "2" ]; then
    cached=$((cached + 1))
    continue
  fi
  python3 -I "$TOOL" check-file "$dest.part" "$rows"
  mv "$dest.part" "$dest"
  fetched=$((fetched + 1))
  echo "fetched shots=$shot_start-$shot_end file_id=$file_id bytes=$size md5=$md5"
done 3< <(tail -n +2 "$SOURCES")
echo "fetch_pass fetched=$fetched cached=$cached"

# Final pass: every pinned file present with the right size, MD5 and layout.
count=0
while IFS=$'\t' read -r -u 3 shot_start shot_end rows filename file_id size md5; do
  dest="$DOWNLOAD_DIR/$filename"
  [ "$(stat -c %s "$dest")" = "$size" ] || { echo "FATAL: size mismatch $dest" >&2; exit 1; }
  [ "$(md5sum "$dest" | cut -d' ' -f1)" = "$md5" ] || { echo "FATAL: MD5 mismatch $dest" >&2; exit 1; }
  python3 -I "$TOOL" check-file "$dest" "$rows"
  count=$((count + 1))
done 3< <(tail -n +2 "$SOURCES")
[ "$count" = "11" ] || { echo "FATAL: expected 11 HDF5 files, checked $count" >&2; exit 1; }

echo "download_summary files=$count bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
