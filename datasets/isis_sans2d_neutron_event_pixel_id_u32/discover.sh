#!/usr/bin/env bash
# Author-time discovery (NOT part of download/build): resolve the pinned
# SANS2D run candidates in scripts/pins.tsv from the public ISIS ICAT catalogue.
#
#   1. POST an anonymous ICAT session (plugin "anon", empty credentials; no
#      account, token or login is involved).
#   2. Keyset-page a JPQL projection over every SANS2D raw run file
#      (SANS2D*.nxs, 12-25 MB) whose investigation is released
#      (releaseDate < CURRENT_TIMESTAMP, i.e. out of the 3-year embargo), has a
#      DOI, and was written on or after 2016-01-01 (122,880-pixel tube-detector
#      era; checked again per file by download.sh and build.sh).
#   3. scripts/select_pins.py keeps up to 3 ranked candidates for each of 72
#      evenly spaced investigations and writes scripts/pins.tsv.
#
# Re-running can change the pins (new releases); the committed pins.tsv is
# what download.sh uses.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${DISCOVER_WORK:-/tmp/autocollect/isis_sans2d_neutron_event_pixel_id_u32/discover}"
ICAT="https://icat.isis.stfc.ac.uk/icat"
mkdir -p "$WORK"
rm -f "$WORK"/page_*.json

SID="$(curl -fsS --max-time 120 -X POST "$ICAT/session" \
  --data-urlencode 'json={"plugin":"anon","credentials":[]}' \
  | python3 -I -c 'import sys, json; print(json.load(sys.stdin)["sessionId"])')"

last=0
page=0
while :; do
  printf '%s' "SELECT df.id, df.name, df.fileSize, df.datafileCreateTime, df.description, i.name, i.visitId, i.doi, i.title, i.releaseDate FROM Datafile df JOIN df.dataset ds JOIN ds.investigation i JOIN i.investigationInstruments ii JOIN ii.instrument inst WHERE inst.name = 'SANS2D' AND df.name LIKE 'SANS2D%.nxs' AND df.fileSize BETWEEN 12000000 AND 25000000 AND i.releaseDate < CURRENT_TIMESTAMP AND i.doi IS NOT NULL AND df.datafileCreateTime > {ts 2016-01-01 00:00:00} AND df.id > $last ORDER BY df.id LIMIT 0,5000" > "$WORK/query.txt"
  out="$WORK/page_$(printf %03d "$page").json"
  curl -fsS --max-time 600 -G "$ICAT/entityManager" \
    --data-urlencode "sessionId=$SID" --data-urlencode "query@$WORK/query.txt" > "$out"
  read -r n last_id < <(python3 -I -c 'import sys, json; d = json.load(open(sys.argv[1])); print(len(d), d[-1][0] if d else 0)' "$out")
  echo "page $page: $n rows"
  (( n < 5000 )) && break
  last="$last_id"
  page=$((page + 1))
done

python3 -I "$RECIPE_DIR/scripts/select_pins.py" --pages "$WORK" --out "$RECIPE_DIR/scripts/pins.tsv"
