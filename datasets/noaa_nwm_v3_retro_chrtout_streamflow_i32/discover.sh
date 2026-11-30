#!/usr/bin/env bash
# Resolve the pinned inventory (scripts/inventory.tsv): for each of the 40
# selected valid times (rule in scripts/nwm_chrtout.py, selected_times), run an
# anonymous S3 ListObjectsV2 request with prefix=<exact key>&max-keys=1 on the
# public noaa-nwm-retrospective-3-0-pds bucket and record key, size, ETag and
# LastModified.  Run once by the recipe author; download.sh does not need it.
# The printed SHA-256 and byte total must be pinned in scripts/nwm_chrtout.py
# (INVENTORY_SHA256, EXPECTED_SOURCE_BYTES).
#
# Usage: bash discover.sh [LISTING_DIR]
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LISTING_DIR="${1:-/tmp/autocollect/noaa_nwm_v3_retro_chrtout_streamflow_i32/listing}"
BUCKET_URL="https://noaa-nwm-retrospective-3-0-pds.s3.amazonaws.com"
PY="$RECIPE_DIR/scripts/nwm_chrtout.py"
mkdir -p "$LISTING_DIR"

n=0
python3 "$PY" keys | while read -r key; do
  out="$LISTING_DIR/$(printf '%02d' "$n").xml"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 \
    --retry-all-errors --max-time 120 --output "$out.part" \
    "$BUCKET_URL/?list-type=2&max-keys=1&prefix=$key"
  mv "$out.part" "$out"
  n=$((n + 1))
done

python3 "$PY" inventory --listing-dir "$LISTING_DIR" --out "$RECIPE_DIR/scripts/inventory.tsv"
