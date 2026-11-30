#!/usr/bin/env bash
# Metadata-only discovery that produced sources.tsv. Not part of the
# download/build/verify path; kept to document how products were resolved.
#
# 1. Fetch the bundle MD5 manifest (MD5 of every file), the data_raw
#    collection inventory (LIDVIDs) and every data_raw/sol_NNNNN/ listing
#    (file sizes).
# 2. Candidates = every traverse ("XM*") EDR science table (.DAT) in data_raw,
#    whatever its file-name config code. Stationary products (XS*: ~5 soundings
#    per mode, 3,050 bytes for config 26) and EDM metadata CSVs are not
#    candidates.
# 3. Fetch every candidate's PDS4 label (~21 KB) and keep a product only when
#    the label itself says: mars2020:config_id 26, gate_frequency 12.5 MHz,
#    number_of_samples 305, 32 sweeps, 150-1200 MHz, sweep_time 3.125 ms,
#    rx/tx attenuation 31/31 dB, calibration false, receive_only false,
#    lis_soundings 0, group_spacing > 0, one Table_Binary at offset 0 with
#    record_length 610 and one 305-repetition SignedMSB2 DN field,
#    records == number_of_soundings, records x 610 == listed DAT size,
#    product_completion_status COMPLETE_CHECKSUM_PASS, LIDVID in the inventory.
# 4. Pin URL, size and bundle MD5 of each DAT and label in sources.tsv,
#    ordered by sol then SCLK.
set -euo pipefail

CANDIDATE_ID="nasa_pds_m2020_rimfax_shallow_sweep_i16"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${DISCOVER_DIR:-${TMPDIR:-/tmp}/${CANDIDATE_ID}_discover}"
BASE="https://pds-geosciences.wustl.edu/m2020/urn-nasa-pds-mars2020_rimfax"
COLL="$BASE/data_raw"
mkdir -p "$WORK/listings" "$WORK/labels"
cd "$WORK"

curl -fsSL --retry 5 --max-time 120 -o top.html "$COLL/"
curl -fsSL --retry 5 --max-time 300 -o inventory.csv "$COLL/collection_data_raw_inventory.csv"
[[ -s bundle.md5 ]] || curl -fsSL --retry 5 --speed-limit 1024 --speed-time 120 -o bundle.md5 "$BASE/urn-nasa-pds-mars2020_rimfax.md5"
grep -o 'sol_[0-9]\{5\}/' top.html | tr -d '/' | sort -u > sols.txt
echo "sols=$(wc -l < sols.txt)"
xargs -P 8 -I{} sh -c '[ -s "listings/$1.html" ] || curl -fsSL --retry 5 --max-time 120 -o "listings/$1.html" "$2/$1/"' _ {} "$COLL" < sols.txt

python3 "$RECIPE_DIR/scripts/rimfax.py" candidates --md5 bundle.md5 --listings listings --out candidates.tsv

# shellcheck disable=SC2016
awk -F'\t' '{x=$2; sub(/\.DAT$/, ".xml", x); print $1 "\t" x}' candidates.tsv \
  | xargs -P 8 -L 1 sh -c '[ -s "labels/$2" ] || { curl -fsSL --retry 5 --max-time 120 -o "labels/$2.part" "$0/$1/$2" && mv "labels/$2.part" "labels/$2"; }' "$COLL"

python3 "$RECIPE_DIR/scripts/rimfax.py" finalize --candidates candidates.tsv --labels labels \
  --inventory inventory.csv --out "$RECIPE_DIR/sources.tsv"
echo "inventory_sha256=$(sha256sum inventory.csv | cut -d' ' -f1) bundle_md5_sha256=$(sha256sum bundle.md5 | cut -d' ' -f1)"
echo "sources_sha256=$(sha256sum "$RECIPE_DIR/sources.tsv" | cut -d' ' -f1)"
