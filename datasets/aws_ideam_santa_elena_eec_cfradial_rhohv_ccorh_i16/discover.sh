#!/usr/bin/env bash
# Metadata-only discovery: documents how sources.tsv was resolved. Issues only
# hour-restricted S3 list-type=2 listings, 80 KiB range GETs (netCDF header +
# metadata variables) and HEADs, all through curl; see scripts/discover.py for
# the selection rule. Writes sources.tsv.new, discover_log.tsv and
# discover_misses.txt into DISCOVER_OUT_DIR (default: this recipe directory).
# The committed sources.tsv is what download.sh enforces; download/build/verify
# never run this.
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT_DIR="${DISCOVER_OUT_DIR:-$RECIPE_DIR}"
mkdir -p "$OUT_DIR"
python3 -I "$RECIPE_DIR/scripts/discover.py" "$OUT_DIR"
