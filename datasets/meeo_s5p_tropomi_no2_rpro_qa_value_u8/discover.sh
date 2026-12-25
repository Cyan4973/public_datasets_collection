#!/usr/bin/env bash
# Resolve the pinned byte-range table scripts/ranges.tsv.  Run once by the
# recipe author; download.sh does not need it.
#
# 1. For each slot day (scripts/s5p_qa.py slot_days: 2018-05-01 + 12*k,
#    k = 0..128, up to 2022-07-25), list the day prefix
#    RPRO/L2__NO2___/YYYY/MM/DD/ with an anonymous S3 ListObjectsV2 request on
#    the public meeo-s5p bucket (virtual-host style, unsigned).  Keys are never
#    guessed: production timestamps vary.
# 2. scripts/s5p_qa.py discover keeps RPRO keys whose processor field is
#    exactly 020400 and whose sensing start is on that day, orders them by
#    distance of the sensing start from 10:00 UTC, walks the first one's HDF5
#    metadata with curl range GETs (16 KiB pages, If-Match on the listed
#    ETag), fetches the single stored chunk of PRODUCT/qa_value, checks
#    structure (fatal on any unexpected layout), Fletcher-32, scanline count
#    and the content rule (next-closest orbit on a row-count/content failure)
#    and writes every touched page run and the chunk extent with its SHA-256
#    to scripts/ranges.tsv.
# The printed SHA-256 and byte total must be pinned in scripts/s5p_qa.py
# (RANGES_SHA256, EXPECTED_DOWNLOAD_BYTES).
#
# Usage: bash discover.sh [WORK_DIR]
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK_DIR="${1:-/tmp/autocollect/meeo_s5p_tropomi_no2_rpro_qa_value_u8/discover}"
BUCKET_URL="https://meeo-s5p.s3.amazonaws.com"
PY="$RECIPE_DIR/scripts/s5p_qa.py"
mkdir -p "$WORK_DIR/listings"

python3 "$PY" prefixes | while read -r prefix; do
  out="$WORK_DIR/listings/$(echo "${prefix%/}" | tr '/' '_').xml"
  [ -s "$out" ] && continue
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 \
    --retry-all-errors --max-time 120 --output "$out.part" \
    "$BUCKET_URL/?list-type=2&prefix=$prefix"
  mv "$out.part" "$out"
done

python3 "$PY" discover --listing-dir "$WORK_DIR/listings" --out "$RECIPE_DIR/scripts/ranges.tsv" \
  2> >(tee "$WORK_DIR/discover.stderr.log" >&2)
