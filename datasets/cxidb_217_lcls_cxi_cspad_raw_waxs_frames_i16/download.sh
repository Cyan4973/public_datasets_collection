#!/usr/bin/env bash
# CXIDB ID 217 (Kalita et al., LCLS CXI, freezing water microdrops): fetch the
# licence page, README.TXT, the X-ray_diffraction_data listing, and the 34
# pinned pure-water R0xxStageN.h5 files listed in scripts/pins.tsv
# (431,898,760 bytes in total). Whole files are needed because the shot index is
# the fastest HDF5 axis (no per-shot byte ranges exist).
#
# Each file: curl -fL -C - into <name>.part (resumable, stall-based limits, no
# hard --max-time), size must equal the pinned Content-Length, then
# scripts/cspad217.py validate parses the HDF5 structure (DetAllType int16
# (32,185,388,N) contiguous, N == pin, EOF consistent) and requires every value
# in 0..16383 (14-bit ADC). A semantically invalid file is deleted and fatal.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="cxidb_217_lcls_cxi_cspad_raw_waxs_frames_i16"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY="$RECIPE_DIR/scripts/cspad217.py"
UA="openzl-public-datasets-acquisition/1.0"
BASE="https://cxidb.org/data/217"

mkdir -p "$DL" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID dir=$DL"

small_get() {  # small_get URL OUT MAXBYTES
  curl --fail --silent --show-error --location --retry 8 --retry-delay 10 --retry-all-errors \
    --connect-timeout 60 --max-time 300 --max-filesize "$3" --user-agent "$UA" \
    --output "$2.part" "$1"
  mv "$2.part" "$2"
}

# 1. Licence evidence, README run-group statement, publication listing.
small_get "https://cxidb.org/id-217.html" "$DL/id-217.html" 2000000
python3 -I "$PY" check-license "$DL/id-217.html"
small_get "$BASE/README.TXT" "$DL/README.TXT" 200000
python3 -I "$PY" check-readme "$DL/README.TXT"
small_get "$BASE/X-ray_diffraction_data/" "$DL/listing.html" 5000000
python3 -I "$PY" check-listing "$DL/listing.html"

# 2. Pinned HDF5 files.
mapfile -t PINS < <(python3 -I "$PY" pins)
n=${#PINS[@]}
i=0
for line in "${PINS[@]}"; do
  i=$((i + 1))
  name="${line%%$'\t'*}"
  len="${line##*$'\t'}"
  out="$DL/$name"
  if [[ -f "$out" && "$(stat -c %s "$out")" == "$len" ]]; then
    if python3 -I "$PY" validate "$out" "$name"; then
      echo "cached $name ($i/$n)"
      continue
    fi
    echo "cached $name failed validation; refetching"
    rm -f "$out"
  fi
  part="$out.part"
  for attempt in 1 2 3 4 5 6; do
    if [[ -f "$part" && "$(stat -c %s "$part")" == "$len" ]]; then break; fi
    if [[ -f "$part" && "$(stat -c %s "$part")" -gt "$len" ]]; then rm -f "$part"; fi
    curl --fail --location --silent --show-error -C - --retry 10 --retry-delay 5 --retry-all-errors \
      --connect-timeout 60 --speed-limit 1024 --speed-time 120 --max-filesize "$((len + 1))" \
      --user-agent "$UA" --output "$part" "$BASE/X-ray_diffraction_data/$name" \
      || echo "curl exited $? for $name (attempt $attempt)"
    if [[ -f "$part" && "$(stat -c %s "$part")" == "$len" ]]; then break; fi
    sleep $((attempt * 15))
  done
  got="$(stat -c %s "$part" 2>/dev/null || echo 0)"
  if [[ "$got" != "$len" ]]; then
    echo "ERROR: $name has $got bytes, pinned Content-Length $len" >&2
    exit 1
  fi
  if ! python3 -I "$PY" validate "$part" "$name"; then
    echo "ERROR: $name is not a valid CXIDB 217 CSPAD file; deleted" >&2
    rm -f "$part"
    exit 1
  fi
  mv "$part" "$out"
  echo "ok $name ($i/$n)"
done

(cd "$DL" && sha256sum R0*.h5 > SHA256SUMS.realized)
echo "files: $(wc -l < "$DL/SHA256SUMS.realized"), bytes: $(du -sb "$DL" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
