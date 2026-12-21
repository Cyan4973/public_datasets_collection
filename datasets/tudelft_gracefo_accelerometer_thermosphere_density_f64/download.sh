#!/usr/bin/env bash
# Fetch the 96 pinned TU Delft GRACE-FO (GRACE-C) accelerometer-derived
# thermosphere density zips, version 02c (GC_DNS_ACC_2018_05..2026_04_v02c),
# plus the CC BY 4.0 license text from the same directory, then validate them
# semantically (sizes, pinned sha256, zip member/CRC, license header, column
# definitions, Fortran format string, parseable rows).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="tudelft_gracefo_accelerometer_thermosphere_density_f64"
BASE_URL="http://thermosphere.tudelft.nl/data/version_02/GRACE_FO_data"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-tudelft-gracefo-density-download/1.0"
EXPECTED_FILES=97
EXPECTED_BYTES=819609869

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# Liveness check (one-byte range GET).
curl --fail --silent --show-error --location --max-time 60 --retry 5 --retry-delay 10 \
  --user-agent "$UA" --range 0-0 --output /dev/null "$BASE_URL/License_CC_BY_4.txt"

n_files=0
n_bytes=0
while IFS=$'\t' read -r name size _lm _etag _sha; do
  [[ "$name" != "file_name" ]] || continue
  target="$DOWNLOAD_DIR/$name"
  if [[ -f "$target" && "$(stat -c %s "$target")" == "$size" ]]; then
    echo "cache_hit $name bytes=$size"
  else
    part="$target.part"
    if [[ -f "$part" && "$(stat -c %s "$part")" -gt "$size" ]]; then
      echo "oversized partial removed $name"
      rm -f "$part"
    fi
    if [[ -f "$part" && "$(stat -c %s "$part")" == "$size" ]]; then
      echo "complete partial $name"
    else
      echo "fetch $name bytes=$size"
      curl --fail --silent --show-error --location --continue-at - \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" --output "$part" "$BASE_URL/$name"
    fi
    actual="$(stat -c %s "$part")"
    if [[ "$actual" != "$size" ]]; then
      echo "size mismatch $name expected=$size actual=$actual" >&2
      exit 1
    fi
    mv "$part" "$target"
  fi
  n_files=$((n_files + 1))
  n_bytes=$((n_bytes + size))
done < "$RECIPE_DIR/files.tsv"

[[ "$n_files" == "$EXPECTED_FILES" ]] || { echo "unexpected file count $n_files" >&2; exit 1; }
[[ "$n_bytes" == "$EXPECTED_BYTES" ]] || { echo "unexpected total bytes $n_bytes" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/check_download.py" \
  --download-dir "$DOWNLOAD_DIR" --files "$RECIPE_DIR/files.tsv" \
  --report "$DOWNLOAD_DIR/validation.tsv"

echo "[$(date -Is)] download done dataset=$DATASET_ID files=$n_files bytes=$n_bytes"
