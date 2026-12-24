#!/usr/bin/env bash
# Author-time discovery (not part of download/build): documents how
# sources.tsv was resolved. Saves the live 22_mo directory listing, lists every
# member of every sheet zip from its central directory (scripts/list_members.py,
# curl HEAD + tail range GETs), then applies the content-blind selection and
# pins LAS header facts (scripts/select_tiles.py, small range GETs).
# Output goes to $OUT (default /tmp/autocollect/<id>/discover); compare the new
# sources.tsv with the committed one before replacing it.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="gipuzkoa_b5m_mm2022_pegasus_trk_mls_laz_z_i32"
OUT="${OUT:-/tmp/autocollect/$DATASET_ID/discover}"
mkdir -p "$OUT"
curl --fail --silent --show-error --location --max-time 120 --retry 5 \
  --output "$OUT/listing.html" "https://b5m.gipuzkoa.eus/lidar/2022/22_mo/"
python3 -I "$RECIPE_DIR/scripts/list_members.py" "$OUT/listing.html" "$OUT/members.tsv"
python3 -I "$RECIPE_DIR/scripts/select_tiles.py" "$OUT/members.tsv" "$OUT/sources.tsv"
if cmp -s "$OUT/sources.tsv" "$RECIPE_DIR/sources.tsv"; then
  echo "sources.tsv unchanged"
else
  echo "sources.tsv differs from the committed pin: $OUT/sources.tsv"
fi
