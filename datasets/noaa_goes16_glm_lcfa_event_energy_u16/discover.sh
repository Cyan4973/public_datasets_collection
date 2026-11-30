#!/usr/bin/env bash
# Resolve the pinned inventory (scripts/inventory.tsv) for the recipe: fetch
# the 24 hourly S3 ListObjectsV2 pages of the public NOAA GOES-16 bucket for
# GLM-L2-LCFA 2024 DOY 140 hours 17-23 and DOY 141 hours 00-16, require every
# key to be a GOES-16 LCFA file on the 20-s start lattice (only the pinned
# missing slots may be absent), and record start, key, size and MD5 ETag.
# Run once by the recipe author; download.sh does not need it.  The printed
# SHA-256 and byte total must be pinned in scripts/glm_energy.py.
#
# Usage: bash discover.sh [LISTING_DIR]
#   (default /tmp/autocollect/noaa_goes16_glm_lcfa_event_energy_u16/listings)
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LISTING_DIR="${1:-/tmp/autocollect/noaa_goes16_glm_lcfa_event_energy_u16/listings}"
BASE_URL="https://noaa-goes16.s3.amazonaws.com"
PY="$RECIPE_DIR/scripts/glm_energy.py"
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
