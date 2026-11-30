#!/usr/bin/env bash
# Fetch a fixed 10,000,000-byte prefix (bytes 0-9999999) of each of the 16
# part*.tar.gz files of Harvard Dataverse doi:10.7910/DVN/JYJJ5W version 1.1
# (CC BY 4.0), plus feature_vector.csv (class labels, metadata only).
# Each part is ~24 GB: never issue an unbounded GET on a part.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dataverse_vsb_covered_conductor_pd_signals_i8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
PREFIX_DIR="$DOWNLOAD_DIR/prefixes"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
TOOL="$RECIPE_DIR/scripts/vsb_tar.py"
VERSION_URL="https://dataverse.harvard.edu/api/datasets/:persistentId/versions/1.1?persistentId=doi:10.7910/DVN/JYJJ5W"
ACCESS_BASE="https://dataverse.harvard.edu/api/access/datafile"
UA="openzl-public-datasets-vsb-pd/1.0"
PREFIX_BYTES=10000000
MIN_MEMBERS_PER_PART=10
FV_ID=10481233
FV_SIZE=192679390
FV_MD5="78abd5d414903a66a764e7eb13ec35c5"

mkdir -p "$PREFIX_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID prefix_bytes=$PREFIX_BYTES"

python3 -I "$TOOL" selftest

# 1. Version 1.1 metadata: license, release state, pinned ids/sizes/MD5s.
meta="$DOWNLOAD_DIR/dataset_version_1.1.json"
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
  --max-time 300 --max-filesize 5000000 --user-agent "$UA" \
  --output "$meta.part" "$VERSION_URL"
mv "$meta.part" "$meta"
python3 -I "$TOOL" check-metadata "$meta" "$SOURCES"

# 2. Bounded prefix of every part. Each curl call re-resolves the Dataverse
# 303 redirect to a fresh presigned S3 URL (never pinned). A partial .part
# file is resumed by requesting only the missing byte range.
fetch_prefix() {
  local part_file="$1" file_id="$2" out="$3"
  local part="$out.part" chunk="$out.chunk" have code attempt
  for attempt in 1 2 3 4 5 6; do
    have=0
    [ -f "$part" ] && have="$(stat -c %s "$part")"
    if [ "$have" -ge "$PREFIX_BYTES" ]; then
      break
    fi
    rm -f "$chunk"
    code="$(curl --fail --silent --show-error --location \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --max-filesize "$((PREFIX_BYTES * 2))" \
      --range "$have-$((PREFIX_BYTES - 1))" --user-agent "$UA" \
      --output "$chunk" --write-out '%{http_code}' \
      "$ACCESS_BASE/$file_id" || true)"
    if [ "$code" = "206" ] && [ -s "$chunk" ]; then
      cat "$chunk" >> "$part"
      echo "  $part_file attempt=$attempt range_start=$have got=$(stat -c %s "$chunk")"
    else
      echo "  WARN: $part_file attempt=$attempt HTTP '$code' (need 206); retrying" >&2
      sleep 10
    fi
    rm -f "$chunk"
  done
  if [ ! -f "$part" ] || [ "$(stat -c %s "$part")" != "$PREFIX_BYTES" ]; then
    echo "FATAL: $part_file prefix has $( [ -f "$part" ] && stat -c %s "$part" || echo 0) bytes, expected $PREFIX_BYTES" >&2
    rm -f "$part"
    exit 1
  fi
  python3 -I "$TOOL" check-prefix "$part" "$part_file" "$MIN_MEMBERS_PER_PART"
  mv "$part" "$out"
}

fetched=0
cached=0
while IFS=$'\t' read -r -u 3 part_file file_id size md5; do
  stem="${part_file%.tar.gz}"
  out="$PREFIX_DIR/$stem.prefix$PREFIX_BYTES.tar.gz"
  if [ -f "$out" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ] \
     && [ "$(stat -c %s "$out")" = "$PREFIX_BYTES" ] \
     && python3 -I "$TOOL" check-prefix "$out" "$part_file" "$MIN_MEMBERS_PER_PART" > /dev/null; then
    cached=$((cached + 1))
    echo "cached $part_file"
    continue
  fi
  rm -f "$out"
  echo "fetch $part_file datafile=$file_id (full object $size bytes, md5 $md5; prefix only)"
  fetch_prefix "$part_file" "$file_id" "$out"
  fetched=$((fetched + 1))
done 3< <(tail -n +2 "$SOURCES")
echo "prefix_pass fetched=$fetched cached=$cached"

# 3. feature_vector.csv (labels; metadata only). Resumable full-file GET.
fv="$DOWNLOAD_DIR/feature_vector.csv"
if [ -f "$fv" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ] && [ "$(stat -c %s "$fv")" = "$FV_SIZE" ] \
   && [ "$(md5sum "$fv" | cut -d' ' -f1)" = "$FV_MD5" ]; then
  echo "cached feature_vector.csv"
else
  rm -f "$fv"
  for attempt in 1 2 3; do
    if [ -f "$fv.part" ] && [ "$(stat -c %s "$fv.part")" -gt "$FV_SIZE" ]; then rm -f "$fv.part"; fi
    if [ ! -f "$fv.part" ] || [ "$(stat -c %s "$fv.part")" -lt "$FV_SIZE" ]; then
      curl --fail --silent --show-error --location -C - \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 --max-filesize "$((FV_SIZE + 1000))" \
        --user-agent "$UA" --output "$fv.part" "$ACCESS_BASE/$FV_ID" || true
    fi
    if [ -f "$fv.part" ] && [ "$(stat -c %s "$fv.part")" = "$FV_SIZE" ]; then
      if [ "$(md5sum "$fv.part" | cut -d' ' -f1)" = "$FV_MD5" ]; then
        break
      fi
      echo "WARN: feature_vector.csv MD5 mismatch (attempt $attempt); refetching" >&2
      rm -f "$fv.part"
    fi
  done
  [ -f "$fv.part" ] && [ "$(stat -c %s "$fv.part")" = "$FV_SIZE" ] \
    && [ "$(md5sum "$fv.part" | cut -d' ' -f1)" = "$FV_MD5" ] \
    || { echo "FATAL: feature_vector.csv not fetched with size $FV_SIZE and MD5 $FV_MD5" >&2; exit 1; }
  head -c 64 "$fv.part" | grep -q '^id_measurement;phase;annotation;' \
    || { echo "FATAL: feature_vector.csv header unexpected" >&2; exit 1; }
  mv "$fv.part" "$fv"
fi

count="$(find "$PREFIX_DIR" -maxdepth 1 -name "*.prefix$PREFIX_BYTES.tar.gz" | wc -l)"
[ "$count" = "16" ] || { echo "FATAL: expected 16 prefixes, found $count" >&2; exit 1; }
echo "download_summary prefixes=$count prefix_bytes_each=$PREFIX_BYTES feature_vector_bytes=$FV_SIZE"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
