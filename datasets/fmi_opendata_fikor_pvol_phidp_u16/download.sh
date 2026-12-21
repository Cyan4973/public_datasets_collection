#!/usr/bin/env bash
# Download the 32 pinned FMI Korpo (fikor) ODIM_H5 PVOL volumes listed in
# volumes.tsv from the anonymous fmi-opendata-radar-volume-hdf5 bucket.
# Each file is checked for exact size, its S3 multipart ETag (recomputed from
# 8 MiB part MD5s), the HDF5 signature, and a full decode of the PHIDP moment
# of all 13 pinned sweeps (task signature, PHIDP coding, deflate-only chunks).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="fmi_opendata_fikor_pvol_phidp_u16"
BASE_URL="https://fmi-opendata-radar-volume-hdf5.s3.amazonaws.com"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
VOLUMES="$RECIPE_DIR/volumes.tsv"
EXPECTED=32
UA="openzl-public-datasets-fmi-phidp/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

validate() {
  python3 -I "$RECIPE_DIR/scripts/validate_download.py" "$1" "$2" "$3"
}

# Liveness: one-byte range GET on the first pinned key.
first_key="$(grep -v '^#' "$VOLUMES" | head -n 1 | cut -f1)"
curl -fsSL --max-time 60 -r 0-0 -o /dev/null --user-agent "$UA" "$BASE_URL/$first_key" \
  || { echo "FATAL: bucket not reachable ($BASE_URL/$first_key)" >&2; exit 1; }

count=0
total=0
while IFS=$'\t' read -r key size etag; do
  case "$key" in ''|'#'*) continue ;; esac
  name="${key##*/}"
  dest="$DOWNLOAD_DIR/$name"
  if [ -f "$dest" ] && validate "$dest" "$size" "$etag"; then
    :
  else
    rm -f "$dest"
    if [ -f "$dest.part" ] && [ "$(stat -c %s "$dest.part")" -gt "$size" ]; then
      rm -f "$dest.part"
    fi
    if [ ! -f "$dest.part" ] || [ "$(stat -c %s "$dest.part")" -lt "$size" ]; then
      echo "fetch $key ($size bytes)"
      curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
        -o "$dest.part" "$BASE_URL/$key"
    fi
    if ! validate "$dest.part" "$size" "$etag"; then
      rm -f "$dest.part"
      echo "FATAL: validation failed for $key" >&2
      exit 1
    fi
    mv "$dest.part" "$dest"
  fi
  count=$((count + 1))
  total=$((total + size))
done < "$VOLUMES"

if [ "$count" -ne "$EXPECTED" ]; then
  echo "FATAL: expected $EXPECTED pinned volumes, got $count" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID volumes=$count bytes=$total"
