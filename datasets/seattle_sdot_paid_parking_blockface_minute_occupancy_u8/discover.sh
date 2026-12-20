#!/usr/bin/env bash
# Documents (and can re-run) how scripts/selected_blockfaces.tsv was resolved.
# Not part of the download/build/verify path. Writes only to the directory given
# as $1 (default /tmp/autocollect/<id>/discover).
#
# 1. One SoQL group query over the whole 2024 table (about 4 minutes server-side):
#    per (sourceelementkey, parkingcategory): count(*), max/sum(paidoccupancy),
#    min/max(parkingspacecount).
# 2. scripts/select_blockfaces.py applies the pinned rule.
# Run on 2026-12-20 against rowsUpdatedAt 1772312435: 1,545 groups
# (1,409 Paid Parking, 135 Restricted Parking Zone, 1 Carpool Parking keys),
# 1,259 paid keys with >= 150,000 rows, 630 selected, 131,030,663 rows.
# Group CSV sha256 9bbde64dff4c52660dce4db372b7200b2c3d4d41d1607d2958e44434e2098bb3 (84,576 bytes).
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${1:-/tmp/autocollect/seattle_sdot_paid_parking_blockface_minute_occupancy_u8/discover}"
mkdir -p "$OUT"
URL="https://data.seattle.gov/resource/snbb-v8b9.csv?\$select=sourceelementkey,parkingcategory,count(*)%20as%20n,max(paidoccupancy)%20as%20mx,sum(paidoccupancy)%20as%20s,min(parkingspacecount)%20as%20cmin,max(parkingspacecount)%20as%20cmax&\$group=sourceelementkey,parkingcategory&\$order=sourceelementkey&\$limit=10000"
curl -fsS --compressed --retry 3 --retry-delay 10 --speed-limit 1 --speed-time 900 -o "$OUT/groups.csv" "$URL"
sha256sum "$OUT/groups.csv"
python3 -B -I "$RECIPE_DIR/scripts/select_blockfaces.py" "$OUT/groups.csv" > "$OUT/selected_blockfaces.tsv"
if cmp -s "$OUT/selected_blockfaces.tsv" "$RECIPE_DIR/scripts/selected_blockfaces.tsv"; then
  echo "selection identical to pinned scripts/selected_blockfaces.tsv"
else
  echo "selection DIFFERS from pinned scripts/selected_blockfaces.tsv (upstream changed?)"
fi
