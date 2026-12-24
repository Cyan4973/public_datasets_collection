#!/usr/bin/env bash
# Download the 664 pinned Juno SRU dark-sky radiation-monitoring EDR frames
# (frames.tsv) from the PDS Ring-Moon Systems Node volume JNOSRU_0001.
# Anonymous HTTPS, ~353 MB in 1,329 files:
#   * INDEX/INDEX.TAB (333,600 bytes), MD5-pinned (value from INDEX.LBL); every
#     frames.tsv label MD5 must equal INDEX.TAB's PRODUCT_LABEL_MD5CHECKSUM;
#   * per frame the detached PDS3 label (.LBL), MD5-pinned in frames.tsv and
#     re-checked for scope (DARK SKY / Radiation / TDI off / 512x512 16-bit
#     MSB_INTEGER, OFFSET 0, SCALING 1.0, ^IMAGE at byte 2881);
#   * per frame the .FIT (529,920 bytes as derived from its FITS header),
#     promoted only when its MD5 equals the label's MD5_CHECKSUM and the FITS
#     header is BITPIX 16, NAXIS 2, 512x512, no BZERO/BSCALE, data at 2880.
# Validated files are skipped on re-runs; partial .part files resume (-C -).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="pds_rings_juno_sru_dark_sky_radiation_frame_dn_i16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE_URL="https://pds-rings.seti.org/holdings/volumes/JNOSRU_xxxx/JNOSRU_0001"
UA="openzl-public-datasets-juno-sru/1.0"
INDEX_MD5="61232c5a004262b0646082c7450ffadc"
JOBS="${JOBS:-6}"
export DOWNLOAD_DIR RECIPE_DIR BASE_URL UA

mkdir -p "$DOWNLOAD_DIR/lbl" "$DOWNLOAD_DIR/fit" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT jobs=$JOBS"

python3 -I "$RECIPE_DIR/scripts/selftest_sru.py"

CURL=(curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors
      --connect-timeout 30 --speed-limit 1024 --speed-time 120 --user-agent "$UA")

# Liveness: the first byte of the first pinned FITS file must be 'S' (SIMPLE).
first="$(awk -F'\t' 'NR==2 {print $2"/"$1}' "$RECIPE_DIR/frames.tsv")"
probe="$("${CURL[@]}" --max-time 60 --range 0-0 "$BASE_URL/$first.FIT")"
if [ "$probe" != "S" ]; then
  echo "FATAL: liveness probe of $first.FIT returned '$probe', expected 'S'" >&2
  exit 1
fi
echo "liveness ok ($first.FIT)"

idx="$DOWNLOAD_DIR/INDEX.TAB"
if [ ! -f "$idx" ] || [ "$(md5sum "$idx" | cut -d' ' -f1)" != "$INDEX_MD5" ]; then
  rm -f "$idx"
  "${CURL[@]}" --output "$idx.part" "$BASE_URL/INDEX/INDEX.TAB"
  got="$(md5sum "$idx.part" | cut -d' ' -f1)"
  if [ "$got" != "$INDEX_MD5" ]; then
    rm -f "$idx.part"
    echo "FATAL: INDEX.TAB MD5 $got != pinned $INDEX_MD5 (volume revised?)" >&2
    exit 1
  fi
  mv "$idx.part" "$idx"
fi
python3 -I "$RECIPE_DIR/scripts/sru.py" check-index --index "$idx" --inventory "$RECIPE_DIR/frames.tsv"

tail -n +2 "$RECIPE_DIR/frames.tsv" | awk -F'\t' '{print $2" "$1}' |
  xargs -P "$JOBS" -n 2 bash "$RECIPE_DIR/scripts/fetch_one.sh"

# Final pass: every pinned frame present and valid; record the FIT MD5 list.
n=0
: > "$DOWNLOAD_DIR/fit.md5.part"
while IFS=$'\t' read -r product rel_dir orbit start exposure lmd5 fmd5; do
  [ -f "$DOWNLOAD_DIR/fit/$product.FIT" ] || { echo "FATAL: missing $product.FIT" >&2; exit 1; }
  got="$(md5sum "$DOWNLOAD_DIR/fit/$product.FIT" | cut -d' ' -f1)"
  [ "$got" = "$fmd5" ] || { echo "FATAL: $product.FIT MD5 $got != $fmd5" >&2; exit 1; }
  echo "$got  $product.FIT" >> "$DOWNLOAD_DIR/fit.md5.part"
  n=$(( n + 1 ))
done < <(tail -n +2 "$RECIPE_DIR/frames.tsv")
mv "$DOWNLOAD_DIR/fit.md5.part" "$DOWNLOAD_DIR/fit.md5"
echo "frames_ok=$n"
echo "total_bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
