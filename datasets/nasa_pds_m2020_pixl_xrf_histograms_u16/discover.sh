#!/usr/bin/env bash
# Metadata-only discovery that produced sources.tsv. Not part of the
# download/build/verify path; kept to document how products were resolved.
#
# 1. Fetch the data_raw_spectroscopy collection listing and every sol_NNNNN/
#    directory listing (259 small HTML pages). Real file names carry version
#    suffixes (___J02.CSV etc.) that the collection inventory does not show,
#    so names and byte sizes come from the listings.
# 2. Fetch the bundle MD5 manifest urn-nasa-pds-mars2020_pixl.md5 (~7.2 MB)
#    and pin the MD5 of every chosen CSV and XML label.
# 3. Candidates = every *ENA__*.CSV (detector A, normal per-PMC histogram)
#    with its .xml label; exactly one version per product exists (the select
#    step fails otherwise). Sorted by file name (= sol, then SCLK), 247
#    candidates. Pick COUNT=30 evenly spaced: index floor((i + 0.5) * 247 / 30).
#    Content-blind: no file was opened to choose.
set -euo pipefail

CANDIDATE_ID="nasa_pds_m2020_pixl_xrf_histograms_u16"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${DISCOVER_DIR:-${TMPDIR:-/tmp}/${CANDIDATE_ID}_discover}"
COLL="https://pds-geosciences.wustl.edu/m2020/urn-nasa-pds-mars2020_pixl/data_raw_spectroscopy/"
MD5URL="https://pds-geosciences.wustl.edu/m2020/urn-nasa-pds-mars2020_pixl/urn-nasa-pds-mars2020_pixl.md5"
COUNT="${COUNT:-30}"
mkdir -p "$WORK/sols"
cd "$WORK"

curl -fsSL --retry 5 --max-time 120 -o listing.html "$COLL"
grep -o 'sol_[0-9]\{5\}/' listing.html | sort -u > sols.txt
echo "sol_directories=$(wc -l < sols.txt)"
xargs -P 8 -I{} sh -c 'n=$(basename "$1"); [ -s "sols/$n.html" ] || curl -fsSL --retry 5 --max-time 120 -o "sols/$n.html" "$2$1"' _ {} "$COLL" < sols.txt
[[ -s pixl.md5 ]] || curl -fsSL --retry 5 --speed-limit 1024 --speed-time 120 -o pixl.md5 "$MD5URL"

python3 -I "$RECIPE_DIR/scripts/pixl.py" select --listing-dir sols --md5 pixl.md5 \
  --count "$COUNT" --expect-candidates 247 --out "$RECIPE_DIR/sources.tsv"
echo "md5_manifest_sha256=$(sha256sum pixl.md5 | cut -d' ' -f1) bytes=$(stat -c %s pixl.md5)"
echo "sources_sha256=$(sha256sum "$RECIPE_DIR/sources.tsv" | cut -d' ' -f1)"
