#!/usr/bin/env bash
# Author-time discovery (not part of the download/build/verify path):
# list the HelioCloud S3 holdings of RBSP-A RBSPICE L2 TOFxEH daily files for
# 2014 and 2015 (ListObjectsV2, continuation tokens followed), then let
# scripts/discover.py walk a 12-day grid from 2014-11-15 to 2015-08-05, check
# each day's instrument configuration with HTTP range reads (header, Duration,
# Sector, FPDU_Energy, FPDU_Quality) and write sources.tsv. Scratch goes to $DISCOVER_DIR
# (default: a fresh mktemp dir).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${DISCOVER_DIR:-$(mktemp -d /tmp/rbspice_tofxeh_discover.XXXXXX)}"
BUCKET="https://gov-nasa-hdrl-data1.s3.amazonaws.com/"
mkdir -p "$WORK/listing" "$WORK/cache"
echo "work dir: $WORK"

for year in 2014 2015; do
  prefix="spdf/cdaweb/data/rbsp/rbspa/l2/rbspice/tofxeh/$year/"
  cont=""
  page=0
  while :; do
    url="${BUCKET}?list-type=2&prefix=${prefix}"
    if [ -n "$cont" ]; then
      url="${url}&continuation-token=$(python3 -I -c 'import sys,urllib.parse;print(urllib.parse.quote(sys.argv[1],safe=""))' "$cont")"
    fi
    out="$WORK/listing/${year}_$(printf %03d "$page").xml"
    curl -fsS --retry 5 --max-time 120 -o "$out" "$url" < /dev/null
    cont="$(python3 -I -c 'import re,sys;m=re.search(r"<NextContinuationToken>(.*?)</NextContinuationToken>",open(sys.argv[1]).read());print(m.group(1) if m else "")' "$out")"
    page=$((page + 1))
    [ -z "$cont" ] && break
  done
done

python3 -I "$RECIPE_DIR/scripts/discover.py" select "$WORK/listing" "$RECIPE_DIR/sources.tsv" "$WORK/cache"
sha256sum "$RECIPE_DIR/sources.tsv"
