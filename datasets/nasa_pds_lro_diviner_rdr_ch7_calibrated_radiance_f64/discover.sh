#!/usr/bin/env bash
# Author-time discovery: resolves the 96 pinned Diviner RDR 10-minute products
# and writes sources.tsv (product, directory, regime, zip size + MD5, TAB size,
# rows, label MD5s, label geometry summary). Metadata only: streams the
# collection MD5 list (~110 MB, filtered on the fly to the 2015-2016 product
# lines, never stored whole), 96 day-directory listings and a few hundred
# 10 KB PDS3 labels into a temporary directory. Not part of the
# download/build/verify path; sources.tsv is committed with the recipe.
# Selection rule: see scripts/discover_helper.py and README.md.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MD5_URL="https://pds-geosciences.wustl.edu/lro/lro-l-dlre-4-rdr-v1/lrodlr_1001_261216.md5"
WORK="$(mktemp -d /tmp/diviner_rdr_discover.XXXXXX)"
trap 'rm -rf "$WORK"' EXIT

curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --speed-limit 1024 --speed-time 120 \
  "$MD5_URL" | tr -d '\r' | grep -E 'data\\201[56]\\[0-9]{6}\\[0-9]{8}\\[0-9]{12}_rdr\.(zip|lbl|xml)$' \
  > "$WORK/md5_subset.txt"
echo "md5 subset lines: $(wc -l < "$WORK/md5_subset.txt")" >&2

python3 -I "$RECIPE_DIR/scripts/discover_helper.py" resolve --md5-subset "$WORK/md5_subset.txt" --work "$WORK" \
  > "$WORK/sources.tsv"
mv "$WORK/sources.tsv" "$RECIPE_DIR/sources.tsv"
awk -F'\t' 'NR > 1 { n++; z += $4; t += $6; r += $7; d[$3]++ } END {
  printf "products=%d zip_bytes=%d tab_bytes=%d rows=%d day=%d night=%d\n", n, z, t, r, d["day"], d["night"] }' \
  "$RECIPE_DIR/sources.tsv"
