#!/usr/bin/env bash
# Resolve the pinned inventory (scripts/inventory.tsv): fetch the S3
# ListObjectsV2 page of the public NOAA GOES-18 bucket for
# ABI-L2-AICEF/2025/<DDD>/18/ for the eight scheduled days of year
# (001, 046, 091, 136, 181, 226, 271, 316), require every key to be a GOES-18
# Mode-6 AICEF file whose start matches its prefix, and keep the earliest
# scan of the hour (key, size, MD5 ETag).  Run once by the recipe author;
# download.sh does not need it.  The printed SHA-256 and byte total are
# pinned in scripts/aicef_pqi.py.
#
# Usage: bash discover.sh [LISTING_DIR]
#   (default /tmp/autocollect/noaa_goes18_abi_l2_aicef_ice_concentration_pqi_word_u32/listings)
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LISTING_DIR="${1:-/tmp/autocollect/noaa_goes18_abi_l2_aicef_ice_concentration_pqi_word_u32/listings}"
BASE_URL="https://noaa-goes18.s3.amazonaws.com"
PY="$RECIPE_DIR/scripts/aicef_pqi.py"
mkdir -p "$LISTING_DIR"

python3 "$PY" prefixes | while read -r prefix; do
  out="$LISTING_DIR/$(echo "${prefix%/}" | tr '/' '_').xml"
  [ -s "$out" ] && continue
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 \
    --retry-all-errors --max-time 120 --output "$out.part" \
    "$BASE_URL/?list-type=2&prefix=$prefix"
  mv "$out.part" "$out"
done

python3 "$PY" inventory --listings "$LISTING_DIR" --out "$RECIPE_DIR/scripts/inventory.tsv"
