#!/usr/bin/env bash
# Documentation of how sources.tsv was resolved (run once at authoring time,
# 2026-12-16; NOT part of the download/build path). Lists the bucket prefix,
# range-fetches the first 48 KiB of every find_sync zip, and applies the
# selection rule in scripts/discover.py. Writes a candidate sources.tsv to
# stdout; excluded keys and reasons go to stderr.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nist_belltest_2015_timetagger_find_sync_timetags_u64"
WORK="$DATA_ROOT/logs/$DATASET_ID/discover"
BASE_URL="https://nist-belltestdata.s3.amazonaws.com"
mkdir -p "$WORK/prefix"

curl -fsS --max-time 60 -o "$WORK/listing.xml" \
  "$BASE_URL/?list-type=2&prefix=belldata/rawdata_from_servers/"
grep -o '<Key>[^<]*_find_sync\.[^<]*\.dat\.zip</Key>' "$WORK/listing.xml" | sed -e 's/<[^>]*>//g' |
while read -r key; do
  out="$WORK/prefix/$(echo "$key" | cut -d/ -f3- | tr / _)"
  [[ -s "$out" ]] || curl -fsS --max-time 60 -r 0-49151 -o "$out" "$BASE_URL/$key"
done
python3 -I "$RECIPE_DIR/scripts/discover.py" "$WORK/listing.xml" "$WORK/prefix"
