#!/usr/bin/env bash
# Documents how crops.tsv was resolved (2026-12-24): one ranged GET of the
# last ~19 KB of the zip (EOCD + central directory), then the content-blind
# crop rule (*_YieldPerHectare.tif, compressed size >= 100,000 bytes).
# Not part of the download/build path; writes only to a scratch directory.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
URL="https://geodata.ucdavis.edu/geodata/crops/monfreda/Monfreda_YieldPerHectare.zip"
TOTAL=20209410
SCRATCH="${SCRATCH:-/tmp/autocollect/ucdavis_geodata_monfreda_earthstat_crop_yield_t_ha_f32/discover}"
mkdir -p "$SCRATCH"
curl -fsS --max-time 60 -r "$((TOTAL - 19410))-$((TOTAL - 1))" -o "$SCRATCH/tail.bin" "$URL"
python3 -I "$RECIPE_DIR/scripts/monfreda.py" discover "$SCRATCH/tail.bin" "$TOTAL" > "$SCRATCH/crops.tsv"
if cmp -s "$SCRATCH/crops.tsv" "$RECIPE_DIR/crops.tsv"; then
  echo "crops.tsv matches the live central directory ($(($(wc -l < "$SCRATCH/crops.tsv") - 1)) crops)"
else
  diff "$RECIPE_DIR/crops.tsv" "$SCRATCH/crops.tsv" || true
  echo "crops.tsv differs from the live central directory" >&2
  exit 1
fi
