#!/usr/bin/env bash
# Authoring tool (not part of the acceptance path): list the DE-1 SAI UV daily
# CDFs on NASA's anonymous HelioCloud S3 mirror of SPDF/CDAWeb (paginated
# ListObjectsV2) and regenerate sources.tsv: N_DAYS daily files evenly spaced
# over the sorted key list, with size, ETag and LastModified pinned.
# Usage: bash discover.sh  (then update SOURCES_SHA256 in scripts/sai.py)
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BUCKET="https://gov-nasa-hdrl-data1.s3.amazonaws.com/"
PREFIX="spdf/cdaweb/data/de/de1/images_sai/uv_sai_cdaweb/"
WORK="$(mktemp -d /tmp/de1_sai_discover.XXXXXX)"
trap 'rm -rf "$WORK"' EXIT
cont=""
page=0
while :; do
  page=$((page + 1))
  url="${BUCKET}?list-type=2&prefix=${PREFIX}"
  if [ -n "$cont" ]; then
    url="${url}&continuation-token=$(python3 -I -c 'import sys,urllib.parse;print(urllib.parse.quote(sys.argv[1],safe=""))' "$cont")"
  fi
  curl --fail --silent --show-error --max-time 300 --retry 5 --output "$WORK/page_$(printf %03d $page).xml" "$url"
  cont="$(python3 -I "$RECIPE_DIR/scripts/discover.py" next-token "$WORK/page_$(printf %03d $page).xml")"
  [ -n "$cont" ] || break
done
python3 -I "$RECIPE_DIR/scripts/discover.py" select --out "$RECIPE_DIR/sources.tsv" "$WORK"/page_*.xml
sha256sum "$RECIPE_DIR/sources.tsv"
