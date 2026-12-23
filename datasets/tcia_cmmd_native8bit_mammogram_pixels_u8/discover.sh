#!/usr/bin/env bash
# Regenerate pinned_series.tsv from the live NBIA catalog (documentation of how
# the pins were resolved; download.sh re-checks the same selection every run).
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
curl -fsS -L --max-time 600 -o "$TMP/series.json" \
  "https://services.cancerimagingarchive.net/nbia-api/services/v1/getSeries?Collection=CMMD"
python3 -I "$RECIPE_DIR/scripts/cmmd_u8.py" select --metadata "$TMP/series.json" --out "$RECIPE_DIR/pinned_series.tsv"
