#!/usr/bin/env bash
# Download the 174 pinned gap-free voltage-clamp ABF1 recordings of Harvard
# Dataverse doi:10.7910/DVN/YIQIBU (version 1.0, CC0) by datafile id, and
# validate size, MD5 and the ABF1 header selection for each file.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dataverse_yiqibu_voltage_clamp_current_i16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
ABF_DIR="$DOWNLOAD_DIR/abf"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
TOOL="$RECIPE_DIR/scripts/yiqibu.py"
VERSION_URL="https://dataverse.harvard.edu/api/datasets/:persistentId/versions/1.0?persistentId=doi:10.7910/DVN/YIQIBU"
ACCESS_BASE="https://dataverse.harvard.edu/api/access/datafile"
UA="openzl-public-datasets-yiqibu-abf/1.0"
EXPECTED_FILES=174
EXPECTED_BYTES=434296320

mkdir -p "$ABF_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$TOOL" selftest

meta="$DOWNLOAD_DIR/dataset_version_1.0.json"
if [ ! -s "$meta" ] || [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 300 --max-filesize 20000000 --user-agent "$UA" \
    --output "$meta.part" "$VERSION_URL"
  mv "$meta.part" "$meta"
fi
python3 -I "$TOOL" check-metadata "$meta" "$SOURCES"

fetched=0
cached=0
while IFS=$'\t' read -r -u 3 filename file_id size md5 _rest; do
  dest="$ABF_DIR/$filename"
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
      if [ "$(stat -c %s "$dest.part")" != "$size" ] \
         || [ "$(md5sum "$dest.part" | cut -d' ' -f1)" != "$md5" ]; then
        rm -f "$dest.part"
      fi
    fi
    if [ ! -f "$dest.part" ] || [ "$(stat -c %s "$dest.part")" -lt "$size" ]; then
      curl --fail --silent --show-error --location -C - \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
        --output "$dest.part" "$ACCESS_BASE/$file_id" || true
    fi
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
    echo "FATAL: could not fetch $filename (datafile $file_id) with size $size and MD5 $md5" >&2
    exit 1
  fi
  python3 -I "$TOOL" check-file "$dest.part" "$filename" "$SOURCES"
  mv "$dest.part" "$dest"
  fetched=$((fetched + 1))
  echo "fetched file=$filename datafile_id=$file_id bytes=$size md5=$md5"
done 3< <(tail -n +2 "$SOURCES")
echo "fetch_pass fetched=$fetched cached=$cached"

# Final pass: every pinned file present with the right size, MD5 and header.
count=0
bytes=0
while IFS=$'\t' read -r -u 3 filename file_id size md5 _rest; do
  dest="$ABF_DIR/$filename"
  [ "$(stat -c %s "$dest")" = "$size" ] || { echo "FATAL: size mismatch $dest" >&2; exit 1; }
  [ "$(md5sum "$dest" | cut -d' ' -f1)" = "$md5" ] || { echo "FATAL: MD5 mismatch $dest" >&2; exit 1; }
  python3 -I "$TOOL" check-file "$dest" "$filename" "$SOURCES" > /dev/null
  count=$((count + 1))
  bytes=$((bytes + size))
done 3< <(tail -n +2 "$SOURCES")
[ "$count" = "$EXPECTED_FILES" ] || { echo "FATAL: expected $EXPECTED_FILES files, checked $count" >&2; exit 1; }
[ "$bytes" = "$EXPECTED_BYTES" ] || { echo "FATAL: expected $EXPECTED_BYTES bytes, found $bytes" >&2; exit 1; }
# Remove .abf files that are no longer pinned (e.g. the five overlapping
# re-saves dropped in repair 1), so the download dir holds only declared files.
declare -A PINNED=()
while IFS=$'\t' read -r -u 3 filename _rest; do PINNED["$filename"]=1; done 3< <(tail -n +2 "$SOURCES")
[ "${#PINNED[@]}" = "$EXPECTED_FILES" ] || { echo "FATAL: pinned name set has ${#PINNED[@]} entries" >&2; exit 1; }
removed=0
while IFS= read -r -d '' f; do
  b="$(basename "$f")"
  if [ -z "${PINNED[$b]:-}" ]; then
    rm -f -- "$f"; removed=$((removed + 1)); echo "removed unpinned file=$b"
  fi
done < <(find "$ABF_DIR" -maxdepth 1 -type f -name '*.abf' -print0)
echo "unpinned_removed=$removed"
stray="$(find "$ABF_DIR" -type f ! -name '*.abf' | wc -l)"
[ "$stray" = "0" ] || echo "warning: $stray non-.abf files (partials) remain in $ABF_DIR"

echo "download_summary files=$count abf_bytes=$bytes"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
