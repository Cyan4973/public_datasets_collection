#!/usr/bin/env bash
# Documentation/re-check tool: re-resolve the pinned plan (sources.tsv).
# Metadata-only: one STAC search page (~440 KB), one SAS request, and per
# probed tile a 64 KB header range plus the single IFD-5 overview tile
# (~0.2 MB). It writes to $OUT (default /tmp/autocollect/<id>/sources.tsv);
# download.sh never runs it and only uses the committed sources.tsv.
# Resolved on 2026-12-19: 348 full-size conus candidates, 82 probed, 48 kept.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="mpc_gnatsgo_nccpi3all_crop_productivity_f32"
WORK="${WORK:-/tmp/autocollect/$DATASET_ID/discover}"
OUT="${OUT:-/tmp/autocollect/$DATASET_ID/sources.tsv}"
mkdir -p "$WORK"
SEARCH_URL='https://planetarycomputer.microsoft.com/api/stac/v1/search?collections=gnatsgo-rasters&limit=1000&fields=id,properties.proj:shape,properties.proj:bbox,assets.nccpi3all.href,assets.nccpi3all.file:size'
curl --globoff -fsSL --retry 5 --max-time 120 -o "$WORK/search.json" "$SEARCH_URL"
curl --globoff -fsSL --retry 5 --max-time 60 -o "$WORK/sas.json" \
  "https://planetarycomputer.microsoft.com/api/sas/v1/token/soils/gnatsgo"
MPC_SAS_QUERY="$(python3 -I "$RECIPE_DIR/scripts/gnatsgo_cog.py" sas "$WORK/sas.json")"
rm -f "$WORK/sas.json"
export MPC_SAS_QUERY
python3 -I "$RECIPE_DIR/scripts/discover.py" "$WORK/search.json" "$OUT" "$WORK" 48
echo "wrote $OUT; compare with $RECIPE_DIR/sources.tsv"
