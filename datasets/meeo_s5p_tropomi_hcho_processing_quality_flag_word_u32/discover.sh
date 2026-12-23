#!/usr/bin/env bash
# Resolve the pinned byte-range table scripts/ranges.tsv.  Run once by the
# recipe author; download.sh does not need it.
#
# 1. For each selected calendar month (rule in scripts/s5p_pqf.py,
#    selected_slots: one slot per month 2019-08 .. 2023-07, RPRO up to 2022-07,
#    OFFL from 2022-08), list day 15 of the month with an anonymous S3
#    ListObjectsV2 request on the public meeo-s5p bucket (virtual-host style,
#    unsigned).
# 2. scripts/s5p_pqf.py discover keeps keys whose filename processor field is
#    exactly 020401, picks the candidate at position (5*i + j) mod n, walks its
#    HDF5 metadata with curl range GETs (16 KiB pages, If-Match on the listed
#    ETag), fetches the stored chunks of
#    PRODUCT/SUPPORT_DATA/DETAILED_RESULTS/processing_quality_flags, checks
#    structure + content rule and writes every touched page run and chunk
#    extent with its SHA-256 to scripts/ranges.tsv.
# The printed SHA-256 and byte total must be pinned in scripts/s5p_pqf.py
# (RANGES_SHA256, EXPECTED_DOWNLOAD_BYTES).
#
# Usage: bash discover.sh [WORK_DIR]
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK_DIR="${1:-/tmp/autocollect/meeo_s5p_tropomi_hcho_processing_quality_flag_word_u32/discover}"
BUCKET_URL="https://meeo-s5p.s3.amazonaws.com"
PY="$RECIPE_DIR/scripts/s5p_pqf.py"
mkdir -p "$WORK_DIR/listings"

python3 "$PY" prefixes | while read -r prefix; do
  out="$WORK_DIR/listings/$(echo "${prefix%/}" | tr '/' '_').xml"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 \
    --retry-all-errors --max-time 120 --output "$out.part" \
    "$BUCKET_URL/?list-type=2&prefix=$prefix"
  mv "$out.part" "$out"
done

python3 "$PY" discover --listing-dir "$WORK_DIR/listings" --out "$RECIPE_DIR/scripts/ranges.tsv" \
  2> >(tee "$WORK_DIR/discover.stderr.log" >&2)
