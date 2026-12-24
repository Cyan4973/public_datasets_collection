#!/usr/bin/env bash
# Documentation of how selection.tsv was resolved (not needed for download).
# Fetches the one-page API listing of NeuroVault collection 1435 (~0.8 MB of
# JSON, 521 images) into a scratch directory and re-runs the deterministic
# selection. Output must equal selection.tsv.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRATCH="${DISCOVER_DIR:-/tmp/autocollect/neurovault_c1435_fsl_feat_subject_zstat_map_f32/discover}"
mkdir -p "$SCRATCH"
curl -fsSL --retry 5 --retry-delay 5 --retry-all-errors --max-time 300 -o "$SCRATCH/images.json.part" \
  "https://neurovault.org/api/collections/1435/images/?format=json&limit=1000"
mv "$SCRATCH/images.json.part" "$SCRATCH/images.json"
python3 -I "$RECIPE_DIR/scripts/select_maps.py" "$SCRATCH/images.json" "$SCRATCH/selection.tsv"
if cmp -s "$SCRATCH/selection.tsv" "$RECIPE_DIR/selection.tsv"; then
  echo "selection.tsv reproduced exactly"
else
  echo "selection differs from pinned selection.tsv (upstream listing changed?)" >&2
  diff "$RECIPE_DIR/selection.tsv" "$SCRATCH/selection.tsv" | head -20 >&2
  exit 1
fi
