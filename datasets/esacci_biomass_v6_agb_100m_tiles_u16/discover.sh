#!/usr/bin/env bash
# Documentation helper (not part of the download/build path): show how
# scripts/tiles.tsv was resolved.  Fetches the CEDA JSON listing of the v6.0
# GeoTIFF epoch-2020 directory (~390 KB) and prints, for the AGB tiles (not
# AGB_SD), the name, size and MD5 of the pinned tiles, plus the counts.
# Writes only under $DATA_DIR/logs/<id>/.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="esacci_biomass_v6_agb_100m_tiles_u16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
LISTING="$LOG_DIR/listing_v6.0_geotiff_2020.json"

curl --fail --silent --show-error --location --max-time 300 \
  --output "$LISTING" "https://data.ceda.ac.uk/neodc/esacci/biomass/data/agb/maps/v6.0/geotiff/2020?json"

python3 - "$LISTING" <<'PY'
import json, sys
items = [x for x in json.load(open(sys.argv[1]))["items"] if x["name"].endswith(".tif")]
agb = [x for x in items if "-AGB-MERGED-" in x["name"]]
sd = [x for x in items if "-AGB_SD-MERGED-" in x["name"]]
print(f"tif files: {len(items)}  AGB: {len(agb)}  AGB_SD: {len(sd)}  AGB bytes: {sum(x['size'] for x in agb)}")
for x in agb:
    if x["name"][:7] in ("N00W070", "N10E020", "N30E100"):
        print("\t".join([x["name"][:7], x["name"], str(x["size"]), x["md5"], x["last_modified"], x["fileset"]]))
PY
