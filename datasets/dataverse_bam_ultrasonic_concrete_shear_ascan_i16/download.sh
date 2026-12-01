#!/usr/bin/env bash
# Fetch the shear-wave Rot00 NPY cubes of three BAM low-frequency ultrasonic
# pulse-echo deposits on Harvard Dataverse (CC0 1.0, version 1.1):
#   doi:10.7910/DVN/0HHJFF  Pk401 (NI USB-6361)
#   doi:10.7910/DVN/NUU0WZ  Pk266 (NI USB-6316)
#   doi:10.7910/DVN/9EID5D  Pk050 (NI USB-6316)
# Per specimen: <...>_Shear(_Wave)_Rot00.npy (520,992,128 B) plus the X/Y/Z
# coordinate vectors (sources.tsv: file id, size, Dataverse MD5). The CSV
# copies, longitudinal-wave (M2503) and Rot90 cubes are not fetched.
# Whole files are fetched (not byte ranges) so that the Dataverse MD5 pins
# the exact bytes and the zero padding can be checked. About 1.563 GB total.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dataverse_bam_ultrasonic_concrete_shear_ascan_i16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
TOOL="$RECIPE_DIR/scripts/us_npy.py"
API="https://dataverse.harvard.edu/api"
UA="openzl-public-datasets-bam-ultrasonic/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$TOOL" selftest

# 1. Version 1.1 metadata: RELEASED, CC0 1.0, no terms override, description
#    tokens (M2502, 2 MS/s, 4000 samples, 2000 mV, DAQ model), and the pinned
#    id / name / directory / size / MD5 / unrestricted state of every file.
for pair in pk401:0HHJFF pk266:NUU0WZ pk050:9EID5D; do
  spec="${pair%%:*}"; doi="${pair#*:}"
  mkdir -p "$DOWNLOAD_DIR/$spec"
  meta="$DOWNLOAD_DIR/$spec/dataset_version_1.1.json"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 300 --max-filesize 5000000 --user-agent "$UA" --output "$meta.part" \
    "$API/datasets/:persistentId/versions/1.1?persistentId=doi:10.7910/DVN/$doi"
  mv "$meta.part" "$meta"
  python3 -I "$TOOL" check-meta "$meta" "$SOURCES" "$spec"
done

md5_ok() { [ -f "$1" ] && [ "$(stat -c %s "$1")" = "$2" ] && [ "$(md5sum "$1" | cut -d' ' -f1)" = "$3" ]; }

# Liveness: one-byte range GET through the 303 redirect (HEAD on the
# presigned S3 URL is refused).
alive() {
  local code
  code="$(curl --silent --location --range 0-0 --max-time 60 --user-agent "$UA" \
    --output /dev/null --write-out '%{http_code}' "$API/access/datafile/$1" || true)"
  [ "$code" = "206" ] || [ "$code" = "200" ]
}

fetched=0; cached=0
while IFS=$'\t' read -r -u 3 spec doi kind file_id filename directory size md5; do
  case "$size" in ''|*[!0-9]*) echo "FATAL: bad size '$size' for $spec/$filename" >&2; exit 1 ;; esac
  [[ "$md5" =~ ^[0-9a-f]{32}$ ]] || { echo "FATAL: bad md5 '$md5' for $spec/$filename" >&2; exit 1; }
  [[ "$file_id" =~ ^[0-9]+$ ]] || { echo "FATAL: bad file id '$file_id' for $spec/$filename" >&2; exit 1; }
  out="$DOWNLOAD_DIR/$spec/$filename"
  if [ "${FORCE_DOWNLOAD:-0}" != "1" ] && md5_ok "$out" "$size" "$md5"; then
    python3 -I "$TOOL" check-file "$out" "$kind" > /dev/null
    echo "cached $spec/$filename"
    cached=$((cached + 1))
    continue
  fi
  rm -f "$out"
  alive "$file_id" || { echo "FATAL: datafile $file_id ($spec/$filename) not reachable" >&2; exit 1; }
  echo "fetch $spec/$filename datafile=$file_id size=$size md5=$md5"
  part="$out.part"
  for attempt in 1 2 3 4 5 6; do
    if [ -f "$part" ] && [ "$(stat -c %s "$part")" -gt "$size" ]; then rm -f "$part"; fi
    if [ ! -f "$part" ] || [ "$(stat -c %s "$part")" -lt "$size" ]; then
      # Each call re-resolves the access API redirect to a fresh presigned URL
      # and resumes the partial file (stall-based abort, no hard time limit).
      curl --fail --silent --show-error --location -C - \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 --max-filesize "$((size + 4096))" \
        --user-agent "$UA" --output "$part" "$API/access/datafile/$file_id" || true
    fi
    if md5_ok "$part" "$size" "$md5"; then
      break
    fi
    if [ -f "$part" ] && [ "$(stat -c %s "$part")" -ge "$size" ]; then
      echo "WARN: $spec/$filename size/MD5 mismatch on attempt $attempt; refetching" >&2
      rm -f "$part"
    fi
    sleep 5
  done
  md5_ok "$part" "$size" "$md5" || { echo "FATAL: $spec/$filename not fetched with size $size and MD5 $md5" >&2; exit 1; }
  python3 -I "$TOOL" check-file "$part" "$kind"
  mv "$part" "$out"
  fetched=$((fetched + 1))
done 3< <(tail -n +2 "$SOURCES")

expected_rows="$(tail -n +2 "$SOURCES" | grep -c .)"
if [ "$((fetched + cached))" != "$expected_rows" ]; then
  echo "FATAL: handled $((fetched + cached)) of $expected_rows pinned files" >&2; exit 1
fi
total="$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
echo "download_summary fetched=$fetched cached=$cached bytes=$total"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
