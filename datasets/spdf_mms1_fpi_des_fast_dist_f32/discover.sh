#!/usr/bin/env bash
# Author-time discovery (not part of the download/build/verify path):
# list the HelioCloud S3 holdings of MMS1 FPI DES fast-survey L2 distributions
# for the selected years, range-read the first 64 KiB of every candidate
# segment file to read the record count of mms1_des_dist_fast, and write
# sources.tsv. Scratch goes to $DISCOVER_DIR (default: a fresh mktemp dir).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${DISCOVER_DIR:-$(mktemp -d /tmp/mms1_fpi_discover.XXXXXX)}"
BUCKET="https://gov-nasa-hdrl-data1.s3.amazonaws.com/"
PREFIX="spdf/cdaweb/data/mms/mms1/fpi/fast/l2/des-dist"
mkdir -p "$WORK/listing" "$WORK/prefix"
echo "work dir: $WORK"

for year in 2015 2016 2017 2019 2020 2021 2022 2023 2024; do
  cont=""
  page=0
  while :; do
    url="${BUCKET}?list-type=2&prefix=${PREFIX}/${year}/"
    if [ -n "$cont" ]; then
      url="${url}&continuation-token=$(python3 -I -c 'import sys,urllib.parse;print(urllib.parse.quote(sys.argv[1],safe=""))' "$cont")"
    fi
    out="$WORK/listing/list_${year}_$(printf %03d "$page").xml"
    curl -fsS --retry 5 --max-time 120 -o "$out" "$url"
    cont="$(python3 -I -c 'import re,sys;m=re.search(r"<NextContinuationToken>(.*?)</NextContinuationToken>",open(sys.argv[1]).read());print(m.group(1) if m else "")' "$out")"
    page=$((page + 1))
    [ -z "$cont" ] && break
  done
done

python3 -I "$RECIPE_DIR/scripts/discover.py" candidates "$WORK/listing" "$WORK/candidates.tsv"

tail -n +2 "$WORK/candidates.tsv" | while IFS=$'\t' read -r seg _year key _rest; do
  out="$WORK/prefix/$seg.bin"
  [ -s "$out" ] && continue
  curl -fsS --retry 5 --max-time 120 --range 0-65535 -o "$out.part" "$BUCKET$key" < /dev/null
  mv "$out.part" "$out"
done

python3 -I "$RECIPE_DIR/scripts/discover.py" select "$WORK/candidates.tsv" "$WORK/prefix" "$RECIPE_DIR/sources.tsv"
sha256sum "$RECIPE_DIR/sources.tsv"
