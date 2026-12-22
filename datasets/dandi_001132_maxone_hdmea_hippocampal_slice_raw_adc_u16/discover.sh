#!/usr/bin/env bash
# Documentation only (not part of download/build/verify): fetch the asset
# listing, the 69 asset records and the 69 LINDI JSON indexes (~27 MB) and print
# selection.tsv (the 27 high-gain recordings and the LINDI offsets of their
# chunks 0.0 / 0.1). This is how selection.tsv was resolved on 2026-12-22; see
# scripts/discover_lindi.py. download.sh re-derives every offset from the HDF5
# chunk B-tree itself and never reads LINDI.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dandi_001132_maxone_hdmea_hippocampal_slice_raw_adc_u16"
OUT="$DATA_ROOT/downloads/$DATASET_ID/discovery"
API="https://api.dandiarchive.org/api/dandisets/001132/versions/0.241130.1903"

mkdir -p "$OUT/lindi" "$OUT/assets"
curl -fsS --max-time 300 -o "$OUT/assets_listing.json" "$API/assets/?page_size=1000&order=path"
python3 -c 'import json,sys; [print(a["asset_id"]) for a in json.load(open(sys.argv[1]))["results"]]' \
  "$OUT/assets_listing.json" | while read -r asset_id; do
  curl -fsS --max-time 300 -o "$OUT/assets/$asset_id.json" "$API/assets/$asset_id/"
  curl -fsS --max-time 300 -o "$OUT/lindi/$asset_id.json" \
    "https://lindi.neurosift.org/dandi/dandisets/001132/assets/$asset_id/nwb.lindi.json"
done
python3 "$RECIPE_DIR/scripts/discover_lindi.py" "$OUT"
