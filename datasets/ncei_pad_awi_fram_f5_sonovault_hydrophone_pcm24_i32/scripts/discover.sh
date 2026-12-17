#!/usr/bin/env bash
# Documents (and can reproduce) how scripts/pinned_files.tsv was resolved:
# for each of the 8 selection dates (2016-08-10 + 45*k days) fetch that day's
# object listing from the public GCS JSON API (one page, ~144 objects, fields
# name/size/md5Hash), pick the first 10-minute FLAC starting at or after
# 12:00:00 UTC, read its first 4 KiB with a range request and parse STREAMINFO.
# Usage: bash scripts/discover.sh WORK_DIR > pinned_files.candidate.tsv
# Metadata-sized probes only (8 listings + 8 x 4 KiB); not part of the download contract.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${1:?usage: discover.sh WORK_DIR}"
mkdir -p "$WORK/listings" "$WORK/headers"
API="https://storage.googleapis.com/storage/v1/b/noaa-passive-bioacoustic/o"
PREFIX="fram/audio/fram_f5-17_sv1088/audio/FRAM_F5-17_SV1088_"
for d in $(python3 -I "$HERE/fram.py" dates); do
  curl -fsSL --retry 5 --retry-all-errors --max-time 120 -o "$WORK/listings/$d.json" \
    "$API?prefix=${PREFIX}${d}-&fields=items(name,size,md5Hash),nextPageToken&maxResults=1000" </dev/null
done
python3 -I "$HERE/fram.py" discover --listing-dir "$WORK/listings" --list-urls |
  while IFS=$'\t' read -r d url; do
    curl -fsSL --retry 5 --retry-all-errors --max-time 60 -r 0-4095 -o "$WORK/headers/$d.bin" "$url" </dev/null
  done
python3 -I "$HERE/fram.py" discover --listing-dir "$WORK/listings" --headers-dir "$WORK/headers"
