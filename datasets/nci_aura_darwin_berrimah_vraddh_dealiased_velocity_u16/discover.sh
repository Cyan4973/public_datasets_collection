#!/usr/bin/env bash
# Documents how volumes.tsv was resolved (run 2026-12-22). Not needed for
# download/build/verify: the selection is pinned in volumes.tsv.
#
# 1. Fetch the THREDDS vol catalogs of AU63 for 2023-2024 and list the days of
#    the pinned era (2023-12-07 02:45 UTC writer change .. 2024-03-31) that
#    have a daily zip.
# 2. Fetch each day's AURA statistics list (list/63_YYYYMMDD_tarlist.txt,
#    ~45 KB) and pick, walking days chronologically, at most one 13-tilt
#    volume per day: the largest (file_sz_kb) among those >= 6000 KB, inside
#    the era and >= 3 h after the previous pick (scripts/discover.py select).
# 3. For each kept day: HEAD the daily zip (content-length, Last-Modified),
#    range-GET its last 128 KiB with explicit start-end offsets (the server
#    rejects open/suffix ranges), parse the central directory, and range-GET
#    the first 512 bytes of the selected member's local header to pin the
#    deflate-stream offset (local extra fields differ from the central ones).
# Prints volumes.tsv to stdout. Work files go to $1 (default: a temp dir).
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BASE="https://thredds.nci.org.au/thredds"
work="${1:-}"
if [ -z "$work" ]; then
  work="$(mktemp -d)"
  trap 'rm -rf "$work"' EXIT
fi
mkdir -p "$work/cat" "$work/tarlist" "$work/probe"
UA="openzl-public-datasets-aura-vraddh/1.0"

for y in 2023 2024; do
  curl -fsS --max-time 120 --user-agent "$UA" -o "$work/cat/catalog_$y.xml" \
    "$BASE/catalog/rq0/63/$y/vol/catalog.xml"
done
python3 -I "$RECIPE_DIR/scripts/discover.py" days "$work/cat" > "$work/days.txt"
while read -r d; do
  [ -s "$work/tarlist/$d.txt" ] && continue
  curl -sS --max-time 120 --user-agent "$UA" -o "$work/tarlist/$d.txt" \
    "$BASE/fileServer/rq0/63/${d:0:4}/list/63_${d}_tarlist.txt" || true
done < "$work/days.txt"
python3 -I "$RECIPE_DIR/scripts/discover.py" select "$work/tarlist" > "$work/candidates.tsv"

while IFS=$'\t' read -r d member _kb _area; do
  url="$BASE/fileServer/rq0/63/${d:0:4}/vol/63_${d}.pvol.zip"
  [ -s "$work/probe/$d.lh" ] && continue  # resumable
  curl -fsS --max-time 120 --user-agent "$UA" -I -o "$work/probe/$d.head" "$url"
  size="$(tr -d '\r' < "$work/probe/$d.head" | awk -F': ' 'tolower($1)=="content-length"{print $2}')"
  curl -fsS --max-time 120 --user-agent "$UA" -r "$((size - 131072))-$((size - 1))" \
    -o "$work/probe/$d.tail" "$url"
  lho="$(python3 -I -c '
import sys
sys.path.insert(0, sys.argv[1])
from zipentry import parse_central_directory
tail = open(sys.argv[2], "rb").read()
for e in parse_central_directory(tail, int(sys.argv[3])):
    if e["name"] == sys.argv[4]:
        print(e["header_offset"])
' "$RECIPE_DIR/scripts" "$work/probe/$d.tail" "$size" "$member")"
  curl -fsS --max-time 120 --user-agent "$UA" -r "$lho-$((lho + 511))" -o "$work/probe/$d.lh" "$url"
done < "$work/candidates.tsv"

python3 -I "$RECIPE_DIR/scripts/discover.py" pin "$work/candidates.tsv" "$work/probe"
