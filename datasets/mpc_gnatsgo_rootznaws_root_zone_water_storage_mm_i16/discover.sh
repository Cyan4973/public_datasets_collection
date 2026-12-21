#!/usr/bin/env bash
# Documentation/re-check tool: re-resolve the pinned plan (sources.tsv) and the
# per-tile probe table (probe_ifd5.tsv). Metadata-only: one STAC search page
# (~440 KB), one SAS request, and per full-size CONUS tile a 16 KB header range
# plus the single IFD-5 overview tile (~0.1-0.2 MB). Writes to /tmp by default;
# download.sh never runs it and only uses the committed sources.tsv.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="mpc_gnatsgo_rootznaws_root_zone_water_storage_mm_i16"
WORK="${WORK:-/tmp/autocollect/$DATASET_ID/discover}"
OUT="${OUT:-/tmp/autocollect/$DATASET_ID/sources.tsv}"
PROBE_OUT="${PROBE_OUT:-/tmp/autocollect/$DATASET_ID/probe_ifd5.tsv}"
K="${K:-96}"
mkdir -p "$WORK"
SEARCH_URL='https://planetarycomputer.microsoft.com/api/stac/v1/search?collections=gnatsgo-rasters&limit=1000&fields=id,properties.proj:shape,properties.proj:bbox,assets.rootznaws.href,assets.rootznaws.file:size'
curl --globoff -fsSL --retry 5 --max-time 120 -o "$WORK/search.json" "$SEARCH_URL"
curl --globoff -fsSL --retry 5 --max-time 60 -o "$WORK/sas.json" \
  "https://planetarycomputer.microsoft.com/api/sas/v1/token/soils/gnatsgo"
MPC_SAS_QUERY="$(python3 -I "$RECIPE_DIR/scripts/gnatsgo_cog.py" sas "$WORK/sas.json")"
rm -f "$WORK/sas.json"
export MPC_SAS_QUERY
python3 -I "$RECIPE_DIR/scripts/discover.py" "$WORK/search.json" "$OUT" "$PROBE_OUT" "$WORK" "$K"
echo "wrote $OUT and $PROBE_OUT; compare with $RECIPE_DIR/sources.tsv and $RECIPE_DIR/probe_ifd5.tsv"
