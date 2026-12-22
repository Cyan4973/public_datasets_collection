#!/usr/bin/env bash
# Documents how sources.tsv was resolved (2026-12-22). Not part of the
# download/build path: fetches the anonymous ListObjectsV2 page of each selected
# year (~13 KB each) into a scratch directory and prints the plan to stdout.
#   bash discover.sh > sources.tsv
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="$(mktemp -d /tmp/ccrs_snowgrain_discover.XXXXXX)"
trap 'rm -rf "$WORK"' EXIT
BUCKET="https://ccrs-modis-albedo.s3.ca-central-1.amazonaws.com"
for y in 2001 2004 2007 2010 2013 2016 2019 2022 2024; do
  curl -fsS --retry 5 --retry-delay 5 --max-time 120 \
    -o "$WORK/list_$y.xml" "$BUCKET/?list-type=2&prefix=$y/Terra_MODIS_Snow_GrainSize"
done
PYTHONDONTWRITEBYTECODE=1 python3 -I "$RECIPE_DIR/scripts/discover.py" "$WORK"
