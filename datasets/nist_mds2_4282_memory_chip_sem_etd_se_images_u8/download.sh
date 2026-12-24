#!/usr/bin/env bash
# Download NIST mds2-4282 v1.0.0 ("Multi-Resolution Spatially Sparse Image
# Collection of Memory Chip") from the NIST Public Data Repository:
#   * 4282_README.txt (4,888 B, sha256 pinned; license statement, instrument)
#   * all 62 FEI TIFF images "sample N/NNN.tif" (11,611,968-11,611,996 B each,
#     719,942,908 B total), resumable curl into .part files
#   * their 62 per-image NexusLIMS metadata JSONs "sample N/NNN.tif.json"
#     (6.2-6.3 kB each), used by verify.sh as an independent metadata check
#   * the published "NNN.tif.sha256" companions (64 B each), compared with the
#     sha256 pinned in scripts/files.tsv (taken from the NIST RMM record)
# A TIFF is kept only when its size and sha256 match the pin AND it parses as
# the documented FEI layout (2048x1887 RGB, 1887 strips of 6144 B, no
# compression) with an INI that names Detector ETD, ResolutionX/Y 2048/1768
# and DatabarHeight 119 (scripts/check_tiff.py).  Anything else is deleted
# and the script fails.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nist_mds2_4282_memory_chip_sem_etd_se_images_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE="https://data.nist.gov/od/ds/ark:/88434/mds2-4282"
README_URL="https://data.nist.gov/od/ds/mds2-4282/4282_README.txt"
README_SHA256="7dd72c46712e2d21a163094812c730a78648c453a92f469acd9b8f6710d6b70a"
UA="openzl-public-datasets/1.0 ($DATASET_ID)"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

CURL=(curl --globoff --fail --silent --show-error --location --retry 10 --retry-delay 5
      --retry-all-errors --connect-timeout 30 --speed-limit 1024 --speed-time 120 --user-agent "$UA")

sha_ok() { echo "$1  $2" | sha256sum -c --status - 2>/dev/null; }

# ------------------------------------------------------------------ README
readme="$DOWNLOAD_DIR/4282_README.txt"
if ! { [[ -f "$readme" ]] && sha_ok "$README_SHA256" "$readme"; }; then
  rm -f "$readme.part"
  "${CURL[@]}" --max-filesize 100000 --output "$readme.part" "$README_URL"
  if ! sha_ok "$README_SHA256" "$readme.part"; then
    echo "FATAL: README sha256 mismatch (got $(sha256sum "$readme.part" | cut -c1-64))" >&2
    rm -f "$readme.part"; exit 1
  fi
  mv "$readme.part" "$readme"
fi
grep -qF "This data is publicly available according to the NIST statements of" "$readme" \
  || { echo "FATAL: README lacks the NIST public-availability statement" >&2; exit 1; }
grep -qF "Everhart-Thornley secondary electron detector" "$readme" \
  || { echo "FATAL: README lacks the ETD instrument statement" >&2; exit 1; }
echo "README ok"

# Liveness: one-byte range GET on the first image.
"${CURL[@]}" --range 0-0 --output /dev/null "$BASE/sample%201/001.tif"

# ------------------------------------------------------------------ images
n=0; bytes=0
while IFS=$'\t' read -r path tsize tsha jsize jsha <&3; do
  [[ -z "$path" || "$path" == \#* ]] && continue
  folder="${path%%/*}"; name="${path##*/}"
  ldir="$DOWNLOAD_DIR/sample${folder#sample }"
  mkdir -p "$ldir"
  url="$BASE/${path// /%20}"
  tif="$ldir/$name"; js="$ldir/$name.json"; sc="$ldir/$name.sha256"

  # published checksum companion must equal the RMM-pinned hash
  if ! { [[ -f "$sc" ]] && [[ "$(tr -d ' \r\n' < "$sc" | cut -c1-64)" == "$tsha" ]]; }; then
    "${CURL[@]}" --max-filesize 1000 --output "$sc.part" "$url.sha256"
    if [[ "$(tr -d ' \r\n' < "$sc.part" | cut -c1-64)" != "$tsha" ]]; then
      echo "FATAL: $path.sha256 companion disagrees with the pinned sha256 $tsha" >&2
      rm -f "$sc.part"; exit 1
    fi
    mv "$sc.part" "$sc"
  fi

  # per-image metadata JSON
  if ! { [[ -f "$js" ]] && sha_ok "$jsha" "$js"; }; then
    rm -f "$js.part"
    "${CURL[@]}" --max-filesize 100000 --output "$js.part" "$url.json"
    if [[ "$(stat -c %s "$js.part")" != "$jsize" ]] || ! sha_ok "$jsha" "$js.part"; then
      echo "FATAL: $path.json size/sha256 mismatch" >&2
      rm -f "$js.part"; exit 1
    fi
    mv "$js.part" "$js"
  fi

  # image
  if [[ -f "$tif" ]] && python3 -I -B "$RECIPE_DIR/scripts/check_tiff.py" "$tif" "$tsize" "$tsha" "$path"; then
    :
  else
    rm -f "$tif"
    part="$tif.part"
    if [[ -f "$part" ]] && (( $(stat -c %s "$part") > tsize )); then
      echo "partial $part larger than pinned size; discarding" >&2
      rm -f "$part"
    fi
    if [[ ! -f "$part" ]] || (( $(stat -c %s "$part") < tsize )); then
      "${CURL[@]}" --continue-at - --output "$part" "$url"
    fi
    if ! python3 -I -B "$RECIPE_DIR/scripts/check_tiff.py" "$part" "$tsize" "$tsha" "$path"; then
      echo "FATAL: $path rejected; deleted" >&2
      rm -f "$part"; exit 1
    fi
    mv "$part" "$tif"
  fi
  n=$((n + 1)); bytes=$((bytes + tsize))
done 3< "$RECIPE_DIR/scripts/files.tsv"

if [[ "$n" != 62 || "$bytes" != 719942908 ]]; then
  echo "FATAL: realized $n images / $bytes bytes, expected 62 / 719942908" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID images=$n tif_bytes=$bytes"
