#!/usr/bin/env bash
# One-time location discovery (run on 2026-12-23; its output is the pinned
# locations.tsv). Not part of download.sh; re-running may change the list.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT_DIR="${1:-/tmp/autocollect/usace_cwms_mvk_hourly_water_surface_elevation_m_f64/discovery}"
mkdir -p "$OUT_DIR"
H='Accept: application/json;version=2'
curl -fsS -G -H "$H" --max-time 300 'https://cwms-data.usace.army.mil/cwms-data/catalog/TIMESERIES' \
  --data-urlencode 'office=MVK' --data-urlencode 'like=^[^.]+\.Elev\.Inst\.1Hour\.0\.DCP-rev$' \
  --data-urlencode 'page-size=5000' -o "$OUT_DIR/catalog_timeseries.json"
curl -fsS -G -H "$H" --max-time 300 'https://cwms-data.usace.army.mil/cwms-data/catalog/LOCATIONS' \
  --data-urlencode 'office=MVK' --data-urlencode 'page-size=5000' -o "$OUT_DIR/catalog_locations.json"
python3 -I "$RECIPE_DIR/scripts/discover.py" --ts-catalog "$OUT_DIR/catalog_timeseries.json" \
  --loc-catalog "$OUT_DIR/catalog_locations.json" --output "$OUT_DIR/locations.tsv"
echo "wrote $OUT_DIR/locations.tsv (compare with $RECIPE_DIR/locations.tsv)"
