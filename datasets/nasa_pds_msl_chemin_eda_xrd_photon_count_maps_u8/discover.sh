#!/usr/bin/env bash
# Metadata-only discovery that produced sources.tsv. Not part of the
# download/build/verify path; kept to document how products were resolved.
#
# 1. Fetch index/index.tab (17,937,660 bytes, MD5 d816fba2dd03a1bda0e483710b723cef,
#    26,535 rows, last-modified 2026-10-30) and the volume MD5 manifest
#    mslcmn_0xxx_261207.md5 (5,722,802 bytes). Candidates = every index row
#    with PRODUCT_TYPE == CHEMIN_EDA (3,309 rows, 319 sols, sol 32-4926); each
#    .img/.lbl must be listed in the MD5 manifest.
# 2. Fetch the detached PDS3 label (.lbl, ~7.4 KB) of every candidate and
#    check it with scripts/chemin.py check_label: RECORD_BYTES 349500,
#    FILE_RECORDS 1, ^HOUSEKEEPING_TABLE at record 1, ^IMAGE at byte 301,
#    exactly the HOUSEKEEPING_TABLE (1 x 300 bytes) and IMAGE (582 x 600,
#    MSB_UNSIGNED_INTEGER, 8 bits) objects, APID 151 ChmnDiffractionAll,
#    MSL:PRODUCT_COMPLETION_STATUS COMPLETE_CHECKSUM_PASS, label MD5 equal to
#    the volume manifest.
# 3. Selection: per sol, sort the eligible products by the label SPACECRAFT_CLOCK_START_COUNT and keep
#    PER_SOL=4 evenly spaced ones (positions floor((2j+1)n/8), j=0..3; all of
#    them when n <= 4). Pin URL, size and MD5 of .img and .lbl in sources.tsv.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CANDIDATE_ID="nasa_pds_msl_chemin_eda_xrd_photon_count_maps_u8"
WORK="${DISCOVER_DIR:-/tmp/autocollect/$CANDIDATE_ID/discover}"
VOL="https://pds-geosciences.wustl.edu/msl/msl-m-chemin-2-edr-v1"
MD5_NAME="${MD5_NAME:-mslcmn_0xxx_261207.md5}"
mkdir -p "$WORK/labels"
cd "$WORK"

[[ -s index.tab ]] || curl -fsSL --retry 5 --speed-limit 1024 --speed-time 120 -o index.tab "$VOL/mslcmn_0xxx/index/index.tab"
[[ -s volume.md5 ]] || curl -fsSL --retry 5 --speed-limit 1024 --speed-time 120 -o volume.md5 "$VOL/$MD5_NAME"
python3 -I "$RECIPE_DIR/scripts/chemin.py" candidates --index index.tab --md5 volume.md5 --out candidates.tsv

for round in 1 2 3 4 5; do
  python3 -I "$RECIPE_DIR/scripts/chemin.py" probes --candidates candidates.tsv --probe-dir labels > todo.tsv
  n=$(wc -l < todo.tsv)
  echo "round=$round label_probes=$n"
  [[ "$n" == 0 ]] && break
  # shellcheck disable=SC2016
  xargs -P 8 -L 1 sh -c '
    curl -fsSL --retry 5 --max-time 120 --max-filesize 100000 -o "labels/$1.lbl.part" "$2" && mv "labels/$1.lbl.part" "labels/$1.lbl"
    true
  ' _ < todo.tsv
done

python3 -I "$RECIPE_DIR/scripts/chemin.py" finalize --candidates candidates.tsv --probe-dir labels \
  --out "$RECIPE_DIR/sources.tsv"
echo "index_md5=$(md5sum index.tab | cut -d' ' -f1) bytes=$(stat -c %s index.tab)"
echo "volume_md5_sha256=$(sha256sum volume.md5 | cut -d' ' -f1) bytes=$(stat -c %s volume.md5)"
echo "sources_sha256=$(sha256sum "$RECIPE_DIR/sources.tsv" | cut -d' ' -f1)"
