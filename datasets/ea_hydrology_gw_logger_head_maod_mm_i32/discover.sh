#!/usr/bin/env bash
# Documents how discovery_selection.tsv was resolved (run on 2026-12-24; not
# part of the download/build path). The collected scope, measures.tsv, is the
# first 124 rows of discovery_selection.tsv (see README, "Scope").
# Fetches the two EA Hydrology listings into OUT_DIR (default
# /tmp/ea_gw_discover) and writes OUT_DIR/measures.tsv with
# scripts/discover.py: every '-gw-logged-i-subdaily-mAOD-qualified' measure
# (period=900) whose station datum is >= 80 m, sorted by notation.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT_DIR="${OUT_DIR:-/tmp/ea_gw_discover}"
API="https://environment.data.gov.uk/hydrology/id"
mkdir -p "$OUT_DIR"
curl --fail --silent --show-error --compressed --max-time 900 \
  -o "$OUT_DIR/measures.json" "$API/measures.json?observedProperty=groundwaterLevel&period=900&_limit=5000"
curl --fail --silent --show-error --compressed --max-time 900 \
  -o "$OUT_DIR/stations.json" "$API/stations.json?observedProperty=groundwaterLevel&_limit=10000"
python3 -I "$RECIPE_DIR/scripts/discover.py" "$OUT_DIR/measures.json" "$OUT_DIR/stations.json" "$OUT_DIR/measures.tsv"
diff -q "$OUT_DIR/measures.tsv" "$RECIPE_DIR/discovery_selection.tsv" && echo "selection unchanged" || echo "selection drifted (the recipe keeps its pin)"
