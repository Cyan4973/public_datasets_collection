#!/usr/bin/env bash
# Metadata-only discovery that produced sources.tsv and excluded.tsv. Not part
# of the download/build/verify path; kept to document how products were
# resolved.
#
# 1. Fetch index/index.tab (17,937,660 bytes, MD5 d816fba2dd03a1bda0e483710b723cef,
#    26,535 rows, releases 0001-0043) and the volume MD5 manifest
#    mslcmn_0xxx_261207.md5 (5,722,802 bytes, sha256 16a7b102...a9a98).
#    Candidates = every index row with PRODUCT_TYPE == CHEMIN_EEA (3,405 rows,
#    329 sols, sol 27-4926, all APID 153, all SCLKs unique). The strict name
#    pattern cm[ab]_<9>eea<11>ch<5>m<1>.dat matches exactly 3,405 .dat entries
#    in the MD5 manifest, one per index row (looser *eea*.dat greps also hit
#    other product names). EE1 / EES and all other CheMin products are never
#    candidates.
# 2. Fetch the 329 sol directory listings (exact byte sizes) to pin the size of
#    every .dat and .lbl. A .dat whose archived size is not 16,684 bytes is
#    excluded (excluded.tsv); its volume MD5 matches the short file, i.e. the
#    product itself is truncated in the archive.
# 3. Pin URL, size and volume-manifest MD5 of every .dat and .lbl in
#    sources.tsv, ordered by (sol, index SCLK).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CANDIDATE_ID="nasa_pds_msl_chemin_eea_energy_histogram_counts_u32"
WORK="${DISCOVER_DIR:-/tmp/autocollect/$CANDIDATE_ID/discover}"
VOL="https://pds-geosciences.wustl.edu/msl/msl-m-chemin-2-edr-v1"
MD5_NAME="${MD5_NAME:-mslcmn_0xxx_261207.md5}"
mkdir -p "$WORK/listings"
cd "$WORK"

[[ -s index.tab ]] || curl -fsSL --retry 5 --speed-limit 1024 --speed-time 120 -o index.tab "$VOL/mslcmn_0xxx/index/index.tab"
[[ -s volume.md5 ]] || curl -fsSL --retry 5 --speed-limit 1024 --speed-time 120 -o volume.md5 "$VOL/$MD5_NAME"

python3 -I "$RECIPE_DIR/scripts/eea.py" listings --index index.tab > listing_urls.tsv
# shellcheck disable=SC2016
xargs -P 4 -L 1 sh -c '
  [ -s "listings/$1.html" ] || { curl -fsSL --retry 5 --max-time 120 -o "listings/$1.html.part" "$2" && mv "listings/$1.html.part" "listings/$1.html"; }
' _ < listing_urls.tsv

python3 -I "$RECIPE_DIR/scripts/eea.py" discover --index index.tab --md5 volume.md5 \
  --listing-dir listings --out "$RECIPE_DIR/sources.tsv" --excluded "$RECIPE_DIR/excluded.tsv"
echo "index_md5=$(md5sum index.tab | cut -d' ' -f1) bytes=$(stat -c %s index.tab)"
echo "volume_md5_sha256=$(sha256sum volume.md5 | cut -d' ' -f1) bytes=$(stat -c %s volume.md5)"
echo "sources_sha256=$(sha256sum "$RECIPE_DIR/sources.tsv" | cut -d' ' -f1)"
