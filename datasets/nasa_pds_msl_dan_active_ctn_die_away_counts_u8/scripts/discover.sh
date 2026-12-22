#!/usr/bin/env bash
# Discovery (documentation of how sources.tsv was resolved; not part of the
# download/build/verify path). Fetches the volume index (index.tab, 15.4 MB)
# and the volume MD5 list (msldan_0xxx_261207.md5, 5.0 MB) into a scratch
# directory, selects every DAN active-mode EDR product (PRODUCT_ID type code
# EAC, characters 14-16), HEADs each .dat for its Content-Length, and writes
# sources.tsv via discover.py.
#
# Usage: bash scripts/discover.sh <scratch_dir> <output_sources_tsv>
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT_DIR="${1:?scratch dir}"
OUT_TSV="${2:?output sources.tsv}"
BASE="https://pds-geosciences.wustl.edu/msl/msl-m-dan-2-edr-v1"
mkdir -p "$OUT_DIR"
curl -fsSL --retry 5 --max-time 600 -o "$OUT_DIR/index.tab" "$BASE/msldan_0xxx/index/index.tab"
curl -fsSL --retry 5 --max-time 600 -o "$OUT_DIR/msldan_0xxx_261207.md5" "$BASE/msldan_0xxx_261207.md5"
python3 -I "$RECIPE_DIR/scripts/discover.py" paths --index "$OUT_DIR/index.tab" > "$OUT_DIR/eac_paths.txt"
: > "$OUT_DIR/heads.tsv"
# Limited concurrency (6) HEAD requests, one per active .dat.
xargs -P 6 -I{} sh -c 'len=$(curl -fsSIL --retry 5 --max-time 60 "$0/msldan_0xxx/$1.dat" | tr -d "\r" | awk -F": " "tolower(\$1)==\"content-length\"{v=\$2} END{print v}"); printf "%s\t%s\n" "$1" "$len"' \
  "$BASE" {} < "$OUT_DIR/eac_paths.txt" >> "$OUT_DIR/heads.tsv"
python3 -I "$RECIPE_DIR/scripts/discover.py" sources --index "$OUT_DIR/index.tab" \
  --md5 "$OUT_DIR/msldan_0xxx_261207.md5" --heads "$OUT_DIR/heads.tsv" > "$OUT_TSV"
echo "wrote $OUT_TSV rows=$(($(wc -l < "$OUT_TSV") - 1))"
