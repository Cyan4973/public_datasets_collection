#!/usr/bin/env bash
# Author-time discovery: resolves the 24 pinned hourly Diviner EDR products
# and writes sources.tsv (product, directory, size, MD5, rows, label MD5,
# start/stop time). Metadata only: fetches the collection MD5 list (~18 MB),
# 24 day-directory listings and 24 PDS3 labels into a temporary directory.
# Not part of the download/build/verify path; sources.tsv is committed with
# the recipe. Set MD5_LIST=/path to reuse an already fetched MD5 list.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BASE="https://pds-geosciences.wustl.edu/lro/lro-l-dlre-2-edr-v1"
HELPER="$RECIPE_DIR/scripts/discover_helper.py"
WORK="$(mktemp -d /tmp/diviner_discover.XXXXXX)"
trap 'rm -rf "$WORK"' EXIT
CURL=(curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --max-time 600)

md5_list="${MD5_LIST:-}"
if [ -z "$md5_list" ]; then
  md5_list="$WORK/lrodlr_0001_260915.md5"
  "${CURL[@]}" --output "$md5_list" "$BASE/lrodlr_0001_260915.md5"
fi

out="$WORK/sources.tsv"
printf 'product\trel_dir\ttab_bytes\ttab_md5\trows\tlbl_md5\tstart_time\tstop_time\n' > "$out"
python3 -I "$HELPER" select --md5-list "$md5_list" | while IFS=$'\t' read -r product rel_dir; do
  "${CURL[@]}" --output "$WORK/listing.html" "$BASE/lrodlr_0001/data/$rel_dir/"
  "${CURL[@]}" --output "$WORK/$product.lbl" "$BASE/lrodlr_0001/data/$rel_dir/${product}_edr.lbl"
  python3 -I "$HELPER" row --product "$product" --rel-dir "$rel_dir" --md5-list "$md5_list" \
    --listing "$WORK/listing.html" --label "$WORK/$product.lbl" >> "$out"
  echo "resolved $product" >&2
done
mv "$out" "$RECIPE_DIR/sources.tsv"
awk -F'\t' 'NR > 1 { n++; b += $3; r += $5 } END { printf "products=%d tab_bytes=%d rows=%d\n", n, b, r }' "$RECIPE_DIR/sources.tsv"
