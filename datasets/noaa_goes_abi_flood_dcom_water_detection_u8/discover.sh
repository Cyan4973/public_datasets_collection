#!/usr/bin/env bash
# Resolve the pinned inventory (scripts/inventory.tsv): fetch the S3
# ListObjectsV2 page of ABI-Flood-Day-TIF/YYYY/MM/DD/ in the public NOAA NODD
# buckets noaa-goes18 and noaa-goes19 for each of the 12 recipe dates, require
# exactly one ABI-Flood-DCOM v1r1 file per AOI (AOI001 from GOES-18, AOI002-004
# from GOES-19) with a single-part MD5 ETag, and record date, AOI, bucket, key,
# size and MD5.  Run once by the recipe author; download.sh does not need it.
# The printed SHA-256 and byte total are pinned in scripts/flood.py.
#
# Usage: bash discover.sh [LISTING_DIR]
#   (default /tmp/autocollect/noaa_goes_abi_flood_dcom_water_detection_u8/listings)
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LISTING_DIR="${1:-/tmp/autocollect/noaa_goes_abi_flood_dcom_water_detection_u8/listings}"
PY="$RECIPE_DIR/scripts/flood.py"
mkdir -p "$LISTING_DIR"

python3 -I "$PY" prefixes | while read -r bucket prefix; do
  date="$(echo "$prefix" | cut -d/ -f2-4 | tr -d /)"
  out="$LISTING_DIR/${bucket}_${date}.xml"
  [ -s "$out" ] && continue
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 \
    --retry-all-errors --max-time 120 --output "$out.part" \
    "https://$bucket.s3.amazonaws.com/?list-type=2&prefix=$prefix"
  mv "$out.part" "$out"
done

python3 -I "$PY" inventory --listings "$LISTING_DIR" --out "$RECIPE_DIR/scripts/inventory.tsv"
