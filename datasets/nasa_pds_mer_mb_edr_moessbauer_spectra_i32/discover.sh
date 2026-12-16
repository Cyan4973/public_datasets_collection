#!/usr/bin/env bash
# Metadata-only discovery: resolve the product list for sources.tsv.
# Fetches the two PDS3 index tables (index/index.tab) and the two volume MD5
# manifests (<volume>_YYMMDD.md5, name resolved from the data-set directory
# listing), then writes sources.tsv: every full 5-block MB EDR product
# (PRODUCT_ID type code "EDR", 163,840-byte .dat) with its .dat/.lbl URLs and
# volume-manifest MD5s. "ED5" rows (block-5-only, 32 KB backup products) are
# excluded. No product payload is downloaded.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HOST="https://pds-geosciences.wustl.edu/mer"
WORK="$(mktemp -d /tmp/mer_mb_discover.XXXXXX)"
trap 'rm -rf "$WORK"' EXIT

for r in mer1 mer2; do
  base="$HOST/$r-m-mb-2-edr-ops-v1"
  curl -fsSL --max-time 120 -o "$WORK/${r}_index.tab" "$base/${r}mb_0xxx/index/index.tab"
  md5name="$(curl -fsSL --max-time 60 "$base/" | grep -o "${r}mb_0xxx_[0-9]\{6\}\.md5" | sort -u | tail -n 1)"
  [[ -n "$md5name" ]] || { echo "no volume MD5 manifest found for $r" >&2; exit 1; }
  curl -fsSL --max-time 120 -o "$WORK/${r}.md5" "$base/$md5name"
  echo "$r index.tab sha256=$(sha256sum "$WORK/${r}_index.tab" | cut -d' ' -f1)"
  echo "$r $md5name sha256=$(sha256sum "$WORK/${r}.md5" | cut -d' ' -f1)"
done

python3 -I "$RECIPE_DIR/scripts/mb.py" plan \
  "$WORK/mer1_index.tab" "$WORK/mer1.md5" "$WORK/mer2_index.tab" "$WORK/mer2.md5" \
  "$RECIPE_DIR/sources.tsv"
echo "sources.tsv sha256=$(sha256sum "$RECIPE_DIR/sources.tsv" | cut -d' ' -f1)"
