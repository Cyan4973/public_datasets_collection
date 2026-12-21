#!/usr/bin/env bash
# Documents how volumes.tsv was resolved (run 2026-12-21). Not needed for
# download/build: the selection is pinned in volumes.tsv.
#
# Fetches the anonymous S3 ListObjectsV2 page of prefix YYYY/MM/DD/fikor/ for
# every day 2023-04-01 .. 2024-08-31 (one page per day, 288 keys, ~100 KB
# each, ~50 MB in total) into a temporary directory and applies the
# deterministic selection rule in scripts/discover.py. Prints the candidate
# table to stdout; it does not overwrite volumes.tsv.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
python3 -I -c '
import datetime as dt
d = dt.date(2023, 4, 1)
while d <= dt.date(2024, 8, 31):
    print(d.strftime("%Y/%m/%d")); d += dt.timedelta(days=1)
' | while read -r day; do
  curl -fsS --max-time 120 -o "$tmp/${day//\//_}.xml" \
    "https://fmi-opendata-radar-volume-hdf5.s3.amazonaws.com/?list-type=2&prefix=$day/fikor/"
done
python3 -I "$RECIPE_DIR/scripts/discover.py" "$tmp"
