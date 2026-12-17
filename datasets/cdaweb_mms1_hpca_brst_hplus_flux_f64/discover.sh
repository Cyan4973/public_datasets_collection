#!/usr/bin/env bash
# Author-time discovery (not part of the download/build/verify path):
# list the HelioCloud S3 holdings of MMS1 HPCA burst L2 ion files for 2017/01
# (paginated ListObjectsV2), keep the v4.1.0 bursts whose start time has no
# other version, take every 6th by start time, range-read the first 64 KiB of
# each chosen object to pin the mms1_hpca_hplus_flux record count, and write
# sources.tsv. Scratch goes to $DISCOVER_DIR (default: a fresh mktemp dir).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${DISCOVER_DIR:-$(mktemp -d /tmp/mms1_hpca_discover.XXXXXX)}"
BUCKET="https://gov-nasa-hdrl-data1.s3.amazonaws.com/"
PREFIX="spdf/cdaweb/data/mms/mms1/hpca/brst/l2/ion/2017/01/"
mkdir -p "$WORK/listing" "$WORK/prefix"
echo "work dir: $WORK"

cont=""
page=0
while :; do
  url="${BUCKET}?list-type=2&prefix=${PREFIX}"
  if [ -n "$cont" ]; then
    url="${url}&continuation-token=$(python3 -I -c 'import sys,urllib.parse;print(urllib.parse.quote(sys.argv[1],safe=""))' "$cont")"
  fi
  out="$WORK/listing/list_$(printf %03d "$page").xml"
  curl -fsS --retry 5 --max-time 120 -o "$out" "$url" < /dev/null
  cont="$(python3 -I -c 'import re,sys;m=re.search(r"<NextContinuationToken>(.*?)</NextContinuationToken>",open(sys.argv[1]).read());print(m.group(1) if m else "")' "$out")"
  page=$((page + 1))
  [ -z "$cont" ] && break
done

python3 -I "$RECIPE_DIR/scripts/discover.py" candidates "$WORK/listing" "$WORK/candidates.tsv"

tail -n +2 "$WORK/candidates.tsv" | while IFS=$'\t' read -r start key _rest; do
  out="$WORK/prefix/$start.bin"
  [ -s "$out" ] && continue
  curl -fsS --retry 5 --max-time 120 --range 0-65535 -o "$out.part" "$BUCKET$key" < /dev/null
  mv "$out.part" "$out"
done

python3 -I "$RECIPE_DIR/scripts/discover.py" select "$WORK/candidates.tsv" "$WORK/prefix" "$RECIPE_DIR/sources.tsv"
sha256sum "$RECIPE_DIR/sources.tsv"
