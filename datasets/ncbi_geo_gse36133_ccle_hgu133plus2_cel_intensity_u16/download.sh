#!/usr/bin/env bash
# Fetch the 80 pinned GSE36133 (CCLE) HG-U133_Plus_2 GCOS CEL v4 .CEL.gz files
# plus small metadata (README.ftp, filelist.txt, 1 MiB series-matrix header
# prefix), then reject semantically invalid payloads.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ncbi_geo_gse36133_ccle_hgu133plus2_cel_intensity_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
CEL_DIR="$DOWNLOAD_DIR/cel"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PINS="$RECIPE_DIR/scripts/pinned_files.tsv"
HELPER="$RECIPE_DIR/scripts/cel_v4.py"
NCBI_FTP="https://ftp.ncbi.nlm.nih.gov"
GEO="$NCBI_FTP/geo"
SERIES_URL="$GEO/series/GSE36nnn/GSE36133"
UA="openzl-public-datasets-ccle-cel/1.0"
EXPECTED_FILES=80
EXPECTED_CEL_BYTES=409290763
MATRIX_PREFIX_BYTES=1048576

mkdir -p "$DOWNLOAD_DIR" "$CEL_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$HELPER" selftest

# Small metadata documents: re-fetched every run so the license and listing
# checks run against live upstream text.
fetch_small() {
  local url="$1" out="$2"
  shift 2
  rm -f "$out.part"
  curl --fail --silent --show-error --location \
    --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 300 --max-filesize 20000000 \
    --user-agent "$UA" "$@" --output "$out.part" "$url"
  mv "$out.part" "$out"
  echo "fetched $(basename "$out") bytes=$(wc -c < "$out" | tr -d ' ') sha256=$(sha256sum "$out" | cut -d' ' -f1)"
}

fetch_small "$NCBI_FTP/README.ftp" "$DOWNLOAD_DIR/README.ftp"
python3 -I "$HELPER" check-license --readme "$DOWNLOAD_DIR/README.ftp"

fetch_small "$SERIES_URL/suppl/filelist.txt" "$DOWNLOAD_DIR/filelist.txt"
python3 -I "$HELPER" check-filelist --filelist "$DOWNLOAD_DIR/filelist.txt" --pins "$PINS"

# Only the metadata header of the 43 MB series matrix is needed (sample
# accession, title = cell line, organism, characteristics, supplementary file
# name); it ends well inside the first 1 MiB of gzip stream. A server that
# ignores the Range header would exceed --max-filesize and fail.
fetch_small "$SERIES_URL/matrix/GSE36133_series_matrix.txt.gz" \
  "$DOWNLOAD_DIR/GSE36133_series_matrix.prefix.gz" --range "0-$((MATRIX_PREFIX_BYTES - 1))"
if [ "$(wc -c < "$DOWNLOAD_DIR/GSE36133_series_matrix.prefix.gz" | tr -d ' ')" != "$MATRIX_PREFIX_BYTES" ]; then
  echo "FATAL: series-matrix prefix is not exactly $MATRIX_PREFIX_BYTES bytes" >&2
  exit 1
fi
python3 -I "$HELPER" check-matrix --matrix "$DOWNLOAD_DIR/GSE36133_series_matrix.prefix.gz" --pins "$PINS"

file_size() {
  if [ -f "$1" ]; then wc -c < "$1" | tr -d ' '; else echo 0; fi
}

# Resumable, stall-bounded fetch of one pinned CEL.gz (no --max-time).
fetch_cel() {
  local url="$1" out="$2" expected="$3"
  local part="$out.part" have attempt rc
  if [ -f "$out" ]; then
    have="$(file_size "$out")"
    if [ "$have" = "$expected" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
      CACHED=$((CACHED + 1))
      return 0
    fi
    echo "refetch $(basename "$out"): local bytes=$have pinned=$expected"
    rm -f "$out"
  fi
  if [ "$(file_size "$part")" -gt "$expected" ]; then
    rm -f "$part"
  fi
  for attempt in 1 2 3 4 5; do
    if [ "$(file_size "$part")" = "$expected" ]; then
      break
    fi
    rc=0
    curl --fail --location --continue-at - --silent --show-error \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" --output "$part" "$url" || rc=$?
    if [ "$rc" != 0 ]; then
      echo "curl attempt=$attempt rc=$rc url=$url partial_bytes=$(file_size "$part")"
      if [ "$(file_size "$part")" -gt "$expected" ]; then
        rm -f "$part"
      fi
      sleep 5
    fi
  done
  have="$(file_size "$part")"
  if [ "$have" != "$expected" ]; then
    echo "FATAL: $(basename "$out") size mismatch after retries: expected=$expected got=$have" >&2
    exit 1
  fi
  mv "$part" "$out"
  FETCHED=$((FETCHED + 1))
}

CACHED=0
FETCHED=0
PINNED=0
PINNED_BYTES=0
while IFS=$'\t' read -r gsm name size _sha256 <&3; do
  if [ "$gsm" = "gsm" ]; then
    continue
  fi
  if [ "$name" != "${gsm}.CEL.gz" ]; then
    echo "FATAL: malformed pin row: $gsm $name" >&2
    exit 1
  fi
  url="$GEO/samples/${gsm%???}nnn/$gsm/suppl/$name"
  fetch_cel "$url" "$CEL_DIR/$name" "$size"
  PINNED=$((PINNED + 1))
  PINNED_BYTES=$((PINNED_BYTES + size))
done 3< "$PINS"

if [ "$PINNED" != "$EXPECTED_FILES" ] || [ "$PINNED_BYTES" != "$EXPECTED_CEL_BYTES" ]; then
  echo "FATAL: pin list covers files=$PINNED bytes=$PINNED_BYTES; expected $EXPECTED_FILES / $EXPECTED_CEL_BYTES" >&2
  exit 1
fi
echo "cel_transfer=ok pinned=$PINNED fetched=$FETCHED cached=$CACHED bytes=$PINNED_BYTES"

# Semantic validation of every file: pinned size and pinned sha256,
# gzip CRC, GCOS CEL v4 magic/version, 1164x1164 geometry, Percentile:75 /
# CellMargin:2 / AlgVersion 6.0, HG-U133_Plus_2 chip, exact file length, every
# MEAN an exact integer in 0..65535, and the degenerate-array thresholds.
# Files with a corrupt gzip stream are deleted so a re-run refetches them.
python3 -I "$HELPER" check-cels --cel-dir "$CEL_DIR" --pins "$PINS" --delete-corrupt

echo "[$(date -Is)] download done dataset=$DATASET_ID"
