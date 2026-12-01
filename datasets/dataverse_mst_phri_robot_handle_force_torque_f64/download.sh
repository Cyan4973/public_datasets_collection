#!/usr/bin/env bash
# Download the 239 pinned trial workbooks (original .xlsx uploads) of Harvard
# Dataverse doi:10.7910/DVN/CC355J version 1.0 (CC0 1.0), re-validating the
# license and every file pin, then size, MD5 and a full structural parse of
# each workbook.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dataverse_mst_phri_robot_handle_force_torque_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
TOOL="$RECIPE_DIR/scripts/phri_xlsx.py"
META_URL="https://dataverse.harvard.edu/api/datasets/:persistentId/versions/1.0?persistentId=doi:10.7910/DVN/CC355J"
ACCESS_BASE="https://dataverse.harvard.edu/api/access/datafile"
EXPECTED_FILES=239
UA="openzl-public-datasets-mst-phri/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$TOOL" selftest

meta="$DOWNLOAD_DIR/dataset_version_1.0.json"
if [ ! -s "$meta" ] || [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 180 --max-filesize 5000000 --user-agent "$UA" \
    --output "$meta.part" "$META_URL"
  mv "$meta.part" "$meta"
fi
python3 -I "$TOOL" check-metadata "$meta" "$SOURCES"

# fetch_one <file_id> <dest> <size> <md5>: resumable fetch of the original
# upload through the access API (each attempt re-resolves the S3 redirect).
# Returns 2 when an already-validated file is present.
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
      --output "$dest.part" "$ACCESS_BASE/$file_id?format=original" || true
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

fetched=0
cached=0
while IFS=$'\t' read -r -u 3 subject block case file_id name size md5; do
  mkdir -p "$DOWNLOAD_DIR/$subject"
  dest="$DOWNLOAD_DIR/$subject/$name"
  rc=0; fetch_one "$file_id" "$dest" "$size" "$md5" || rc=$?
  if [ "$rc" = "2" ]; then
    cached=$((cached + 1))
    continue
  fi
  python3 -I "$TOOL" check-file "$dest.part" >/dev/null || { echo "FATAL: workbook parse failed for $subject/$name (file id $file_id)" >&2; exit 1; }
  mv "$dest.part" "$dest"
  fetched=$((fetched + 1))
  echo "fetched $subject/$name file_id=$file_id bytes=$size md5=$md5"
done 3< <(tail -n +2 "$SOURCES")
echo "fetch_pass fetched=$fetched cached=$cached"

# Final pass: every pinned file present with the right size and MD5.
count=0
total=0
while IFS=$'\t' read -r -u 3 subject block case file_id name size md5; do
  dest="$DOWNLOAD_DIR/$subject/$name"
  [ "$(stat -c %s "$dest")" = "$size" ] || { echo "FATAL: size mismatch $dest" >&2; exit 1; }
  [ "$(md5sum "$dest" | cut -d' ' -f1)" = "$md5" ] || { echo "FATAL: MD5 mismatch $dest" >&2; exit 1; }
  count=$((count + 1))
  total=$((total + size))
done 3< <(tail -n +2 "$SOURCES")
[ "$count" = "$EXPECTED_FILES" ] || { echo "FATAL: expected $EXPECTED_FILES workbooks, checked $count" >&2; exit 1; }

echo "download_summary files=$count workbook_bytes=$total dir_bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
