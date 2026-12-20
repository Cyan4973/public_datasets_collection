#!/usr/bin/env bash
# Author-time discovery (NOT part of download/build): resolve the pinned EMU
# run candidates in scripts/pins.tsv from the public ISIS ICAT catalogue.
#
#   1. POST an anonymous ICAT session (plugin "anon", empty credentials; no
#      account, token or login is involved).
#   2. Keyset-page (df.id > last, ORDER BY df.id) a JPQL projection over every
#      EMU muon NeXus v2 raw run file (EMU*.nxs_v2) whose investigation is
#      released (releaseDate < CURRENT_TIMESTAMP, i.e. out of the 3-year
#      embargo) and has a DOI. 2026-12-20: 36,569 files, 187 investigations,
#      2012-02 .. 2021-06, 30.6 GB in total.
#   3. scripts/select_pins.py keeps up to 12 size-ranked candidates (<= 1.5 MB)
#      for every investigation and writes scripts/pins.tsv.
#
# Re-running can change the pins (new releases); the committed pins.tsv is
# what download.sh uses.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${DISCOVER_WORK:-/tmp/autocollect/isis_emu_musr_positron_histogram_counts_u16/discover}"
ICAT="https://icat.isis.stfc.ac.uk/icat"
mkdir -p "$WORK"
rm -f "$WORK"/page_*.json

SID="$(curl -fsS --max-time 120 -X POST "$ICAT/session" \
  --data-urlencode 'json={"plugin":"anon","credentials":[]}' \
  | python3 -I -c 'import sys, json; print(json.load(sys.stdin)["sessionId"])')"

last=0
page=0
while :; do
  printf '%s' "SELECT df.id, df.name, df.fileSize, df.datafileCreateTime, df.description, i.name, i.visitId, i.doi, i.title, i.releaseDate FROM Datafile df JOIN df.dataset ds JOIN ds.investigation i JOIN i.investigationInstruments ii JOIN ii.instrument inst WHERE inst.name = 'EMU' AND df.name LIKE 'EMU%.nxs_v2' AND i.releaseDate < CURRENT_TIMESTAMP AND i.doi IS NOT NULL AND df.id > $last ORDER BY df.id LIMIT 0,5000" > "$WORK/query.txt"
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
