#!/usr/bin/env bash
# Metadata-only discovery that produced sources.tsv (not run by the driver).
#
# 1. Fetch CHECKSUM.TXT (volume MD5 manifest, ~2 MB), the DATA/FIPS_PHA/<year>/
#    listings for 2011..2015 and every month directory they link to (names
#    such as 121_151_MAY are taken from the year listing, never hard-coded).
# 2. scripts/fips_pha.py plan: daily FIPP_P*EDR_V1.DAT products from
#    2011 DOY 084 (first product after Mercury orbit insertion on 2011-03-18)
#    to the end of the mission (2015 DOY 120), drop stubs listed below 100 KiB,
#    keep every 12th remaining product starting with the first.
# 3. Fetch the detached .LBL of each chosen product (ROWS, phase) and
#    scripts/fips_pha.py pin: URL, exact byte size (ROWS*38 for the DAT), and
#    CHECKSUM.TXT MD5 of every DAT and LBL.
# Transfer: ~2.5 MB of listings/checksums + ~150 labels of ~1.9 KB.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
[[ "$DATA_DIR" = /* ]] || DATA_DIR="$REPO_ROOT/$DATA_DIR"
CANDIDATE_ID="nasa_pds_messenger_fips_pha_ion_tof_u16"
WORK="$DATA_DIR/discover/$CANDIDATE_ID"
LOG_DIR="$DATA_DIR/logs/$CANDIDATE_ID"
BASE="https://pds-ppi.igpp.ucla.edu/data/MESS-E_V_H_SW-EPPS-2-FIPS-RAWDATA-V2.0"
mkdir -p "$WORK/list" "$WORK/labels" "$LOG_DIR"
exec > >(tee "$LOG_DIR/discover.latest.log") 2>&1

c() { curl -fsS --retry 5 --retry-delay 5 --max-time 300 "$@"; }

c -o "$WORK/CHECKSUM.TXT" "$BASE/CHECKSUM.TXT"
listings=()
for y in 2011 2012 2013 2014 2015; do
  c -o "$WORK/list/$y.html" "$BASE/DATA/FIPS_PHA/$y/"
  for m in $(grep -o 'href="[0-9]\{3\}_[0-9]\{3\}_[A-Z]\{3\}/"' "$WORK/list/$y.html" | cut -d'"' -f2 | tr -d /); do
    c -o "$WORK/list/${y}_$m.html" "$BASE/DATA/FIPS_PHA/$y/$m/"
    listings+=(--listing "$WORK/list/${y}_$m.html")
  done
done

python3 -I "$RECIPE_DIR/scripts/fips_pha.py" plan "${listings[@]}" --out "$WORK/plan.txt"
while read -r y d m; do
  f="FIPP_P${y}${d}EDR_V1.LBL"
  [[ -s "$WORK/labels/$f" ]] || c -o "$WORK/labels/$f" "$BASE/DATA/FIPS_PHA/$y/$m/$f"
done < "$WORK/plan.txt"
python3 -I "$RECIPE_DIR/scripts/fips_pha.py" pin --plan "$WORK/plan.txt" --labels "$WORK/labels" \
  --checksum "$WORK/CHECKSUM.TXT" --out "$WORK/sources.tsv"
echo "wrote $WORK/sources.tsv; copy it to $RECIPE_DIR/sources.tsv and update pinned totals"
