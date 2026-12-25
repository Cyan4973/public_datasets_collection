#!/usr/bin/env bash
# Range-fetch the ToF-SIMS m/z channel TIFFs of NIST mds2-2719 v1.0.0 from the
# single 5,734,378,271-byte ZIP64 "ToF-SIMS-NMFk NIST Data Publication.zip"
# without downloading the archive (most of it is the proprietary raw .itm/.ita
# files, which are not used).
#
# 1. readme.txt (sha256 pinned) and the NIST RMM record (license URL, public
#    access, zip size and sha256 must equal the pins).
# 2. Zip tail (last 65,536 B) -> ZIP64 EOCD: entry count, CD offset and size
#    must equal the pins.
# 3. Exact central directory (205,575 B, sha256 pinned): the 1,280 m/z channel
#    members must form exactly five contiguous byte runs (one per sample
#    folder, 166,547,777 B in total); the three "(0) - 0.0.tif" total-ion
#    images and the three top-level "Mask ..." copies are the only other TIFFs.
# 4. Each run is fetched in 8 MiB ranged chunks appended to run<k>.zipspan.part
#    (resumable: a re-run continues from the current .part length). Every chunk
#    must come back as HTTP 206 with the exact Content-Range. A completed run is
#    validated member by member (local header == central directory, inflate,
#    CRC-32, TIFF = 8-bit PackBits palette, 1 row/strip, pinned raster side,
#    every strip decodes to exactly one row) before it is renamed into place.
# Re-runs reuse validated files; FORCE_DOWNLOAD=1 starts over.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nist_mds2_2719_iontof_tofsims_ion_image_index_u8"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
TOOL="$RECIPE_DIR/scripts/tofsims.py"
ZIP_URL="https://data.nist.gov/od/ds/ark:/88434/mds2-2719/ToF-SIMS-NMFk%20NIST%20Data%20Publication.zip"
README_URL="https://data.nist.gov/od/ds/mds2-2719/readme.txt"
RMM_URL="https://data.nist.gov/rmm/records?@id=ark:/88434/mds2-2719"
ZIP_TOTAL=5734378271
CHUNK=$((8 * 1024 * 1024))
UA="openzl-public-datasets/1.0 ($DATASET_ID)"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$DL" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
  rm -rf "$DL/runs" "$DL/tail.bin" "$DL/tail.bin.h" "$DL/cd.bin" "$DL/cd.bin.h" "$DL/readme.txt" "$DL/rmm_record.json"
fi
mkdir -p "$DL/runs"

py() { python3 -I -B "$TOOL" "$@"; }
CURL=(curl --globoff --fail --silent --show-error --location --retry 10 --retry-delay 5
      --retry-all-errors --connect-timeout 30 --speed-limit 1024 --speed-time 120 --user-agent "$UA")

# range START END OUT : exact inclusive byte range of the zip; headers to OUT.h
range() {
  local start="$1" end="$2" out="$3"
  rm -f "$out.tmp" "$out.h.tmp"
  "${CURL[@]}" --max-filesize "$((end - start + 1 + 4096))" --range "$start-$end" \
    --dump-header "$out.h.tmp" --output "$out.tmp" "$ZIP_URL"
  py check-range --headers "$out.h.tmp" --file "$out.tmp" --start "$start" --end "$end" >/dev/null
  mv "$out.h.tmp" "$out.h"
  mv "$out.tmp" "$out"
}

# 1. readme + RMM record (license evidence and archive pins)
if [ ! -s "$DL/readme.txt" ] || ! py check-readme --file "$DL/readme.txt" >/dev/null 2>&1; then
  "${CURL[@]}" --max-filesize 100000 --output "$DL/readme.txt.part" "$README_URL"
  mv "$DL/readme.txt.part" "$DL/readme.txt"
fi
py check-readme --file "$DL/readme.txt"
"${CURL[@]}" --max-time 300 --max-filesize 2000000 --output "$DL/rmm_record.json.part" "$RMM_URL"
mv "$DL/rmm_record.json.part" "$DL/rmm_record.json"
py check-rmm --file "$DL/rmm_record.json"

# liveness: one-byte range GET with redirects followed
"${CURL[@]}" --max-filesize 4096 --range 0-0 --output /dev/null "$ZIP_URL"

# 2. tail -> central directory location
t="$DL/tail.bin"
ts=$((ZIP_TOTAL - 65536)); te=$((ZIP_TOTAL - 1))
if [ ! -s "$t" ] || [ ! -s "$t.h" ] || ! py check-range --headers "$t.h" --file "$t" --start "$ts" --end "$te" >/dev/null 2>&1; then
  range "$ts" "$te" "$t"
fi
read -r cs ce <<<"$(py locate --tail "$t")"
echo "central directory: bytes $cs-$ce"

# 3. exact central directory
c="$DL/cd.bin"
if [ ! -s "$c" ] || ! py check-cd --cd "$c" >/dev/null 2>&1; then
  range "$cs" "$ce" "$c"
fi
mapfile -t RUN_LINES < <(py check-cd --cd "$c")
[ "${#RUN_LINES[@]}" = 5 ] || { echo "FATAL: expected 5 runs, got ${#RUN_LINES[@]}" >&2; exit 1; }

# 4. channel runs
total=0
for line in "${RUN_LINES[@]}"; do
  read -r k start end_excl count folder <<<"$line"
  need=$((end_excl - start))
  final="$DL/runs/run${k}_${folder}.zipspan"
  part="$final.part"
  if [ -s "$final" ] && py check-run --cd "$c" --run "$k" --file "$final" >/dev/null 2>&1; then
    echo "run $k ($folder): cached, $need bytes, $count members"
    total=$((total + need)); continue
  fi
  rm -f "$final"
  [ -f "$part" ] || : > "$part"
  have=$(stat -c %s "$part")
  if [ "$have" -gt "$need" ]; then echo "run $k: .part larger than expected, discarding"; : > "$part"; have=0; fi
  while [ "$have" -lt "$need" ]; do
    a=$((start + have))
    b=$((a + CHUNK - 1)); [ "$b" -ge "$end_excl" ] && b=$((end_excl - 1))
    ck="$DL/runs/run${k}.chunk"
    range "$a" "$b" "$ck"
    cat "$ck" >> "$part"
    rm -f "$ck" "$ck.h"
    have=$(stat -c %s "$part")
    echo "run $k ($folder): $have / $need bytes"
  done
  if ! py check-run --cd "$c" --run "$k" --file "$part"; then
    echo "FATAL: run $k ($folder) failed validation; deleted" >&2
    rm -f "$part"; exit 1
  fi
  mv "$part" "$final"
  total=$((total + need))
done

if [ "$total" != 166547777 ]; then
  echo "FATAL: run bytes $total != 166547777" >&2; exit 1
fi
du -sb "$DL" | awk '{print "download_dir_bytes=" $1}'
echo "[$(date -Is)] download done dataset=$DATASET_ID run_bytes=$total"
