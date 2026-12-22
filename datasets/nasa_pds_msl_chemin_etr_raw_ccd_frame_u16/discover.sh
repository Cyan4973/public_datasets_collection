#!/usr/bin/env bash
# Metadata-only discovery that produced sources.tsv. Not part of the
# download/build/verify path; kept to document how frames were resolved.
#
# 1. Fetch index/index.tab (17,937,660 bytes, MD5 d816fba2dd03a1bda0e483710b723cef,
#    26,535 rows) and the volume MD5 manifest mslcmn_0xxx_261207.md5
#    (5,722,802 bytes, sha256 16a7b102...). Candidates = every index row with
#    PRODUCT_TYPE == CHEMIN_ETR (2,741 products, 356 sols, sol 12-4926).
# 2. Fetch every candidate's detached PDS3 label (~8 KB) and check it
#    (scripts/etr.py check_label): one TRANSMIT_RAW_TABLE, ROW_BYTES 698716,
#    RECORD_BYTES = ROWS x 698716, APID 162 ChmnTransmitRaw,
#    COMPLETE_CHECKSUM_PASS, label MD5 equal to the volume manifest.
# 3. For every row of every product (ROWS 0-20; 14,141 frames), fetch the
#    312-byte frame header + housekeeping with an HTTP byte range, and keep
#    frames whose header words are (698712, 0x4FA00001, 698700), whose
#    acquisition parameters are nominal (582 CCD rows, 10 s integration, no
#    onboard thresholding) and whose INSTRUMENT_STATUS has ANALYSIS_MODE,
#    XRAY_SOURCE_ENABLE_ASSERT, XRAY_SOURCE_POWER_MODE and
#    CRYO_COOLER_COOLING_MODE set; drop later copies of a housekeeping
#    acquisition key (TIME, RAW_FRAME_NUMBER) already seen (re-downlinks).
# 4. Per sol keep FRAMES_PER_SOL evenly spaced eligible frames (in SCLK,row
#    order), fetch each selected row's 4-byte SCI_FRAME_CHECKSUM, and pin
#    URL, row offset, header SHA-256, checksum word and label MD5 in sources.tsv.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CANDIDATE_ID="nasa_pds_msl_chemin_etr_raw_ccd_frame_u16"
WORK="${DISCOVER_DIR:-/tmp/autocollect/$CANDIDATE_ID/discover}"
VOL="https://pds-geosciences.wustl.edu/msl/msl-m-chemin-2-edr-v1"
MD5_NAME="${MD5_NAME:-mslcmn_0xxx_261207.md5}"
ETR="$RECIPE_DIR/scripts/etr.py"
mkdir -p "$WORK/labels" "$WORK/headers" "$WORK/tails"
cd "$WORK"

[[ -s index.tab ]] || curl -fsSL --retry 5 --speed-limit 1024 --speed-time 120 -o index.tab "$VOL/mslcmn_0xxx/index/index.tab"
[[ -s volume.md5 ]] || curl -fsSL --retry 5 --speed-limit 1024 --speed-time 120 -o volume.md5 "$VOL/$MD5_NAME"
python3 -I "$ETR" candidates --index index.tab --md5 volume.md5 --out candidates.tsv

# fetch_ranges <dir> <plan.tsv>: plan rows are name, url, byte range ("0-" = whole file)
fetch_ranges() {
  # shellcheck disable=SC2016
  xargs -P 12 -L 1 sh -c '
    curl -fsSL --retry 5 --max-time 120 --max-filesize 200000 -r "$3" -o "$0/$1.part" "$2" && mv "$0/$1.part" "$0/$1"
    true
  ' "$1" < "$2"
}

for round in 1 2 3; do
  python3 -I "$ETR" labelplan --candidates candidates.tsv --label-dir labels | awk -F'\t' '{print $1"\t"$2"\t0-"}' > todo.tsv
  echo "round=$round labels_todo=$(wc -l < todo.tsv)"; [[ -s todo.tsv ]] || break
  fetch_ranges labels todo.tsv
done
for round in 1 2 3; do
  python3 -I "$ETR" rowplan --candidates candidates.tsv --label-dir labels --header-dir headers > todo.tsv
  echo "round=$round headers_todo=$(wc -l < todo.tsv)"; [[ -s todo.tsv ]] || break
  fetch_ranges headers todo.tsv
done
python3 -I "$ETR" select --candidates candidates.tsv --label-dir labels --header-dir headers --out selected.tsv
for round in 1 2 3; do
  python3 -I "$ETR" tailplan --selected selected.tsv --tail-dir tails > todo.tsv
  echo "round=$round tails_todo=$(wc -l < todo.tsv)"; [[ -s todo.tsv ]] || break
  fetch_ranges tails todo.tsv
done
python3 -I "$ETR" finalize --selected selected.tsv --tail-dir tails --out "$RECIPE_DIR/sources.tsv"
echo "index_md5=$(md5sum index.tab | cut -d' ' -f1) bytes=$(stat -c %s index.tab)"
echo "volume_md5_sha256=$(sha256sum volume.md5 | cut -d' ' -f1) bytes=$(stat -c %s volume.md5)"
echo "sources_sha256=$(sha256sum "$RECIPE_DIR/sources.tsv" | cut -d' ' -f1)"
