#!/usr/bin/env bash
# Documents how sources.tsv was resolved (metadata probes only; never fetches whole files).
#  1. MAST Mast.Caom.Filtered: PUBLIC level-3 JWST NIRCAM/IMAGE observations -> caom.json
#  2. scripts/discover.py: observation-level full-frame LW i2d products, programs in a fixed
#     sha256 order, at most 3 observations per program (deepest first); range-read header walk
#     by EXTNAME (PRIMARY ... CON ... HDRTAB), input-count and size selection, a 16-row CON
#     stripe, and version-id pinning; writes sources.tsv.
# Scratch goes to $DISCOVER_DIR (default /tmp/autocollect/<id>/discover), not into the recipe.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="mast_jwst_nircam_lw_i2d_context_bitmask_i32"
DISCOVER_DIR="${DISCOVER_DIR:-/tmp/autocollect/$DATASET_ID/discover}"
UA="openzl-public-datasets-jwst-nircam-i2d-con/1.0"
mkdir -p "$DISCOVER_DIR"

request='{"service":"Mast.Caom.Filtered","format":"json","params":{"columns":"proposal_id,obs_id,target_name,t_exptime,filters,s_ra,s_dec,t_min","filters":[{"paramName":"obs_collection","values":["JWST"]},{"paramName":"instrument_name","values":["NIRCAM/IMAGE"]},{"paramName":"dataRights","values":["PUBLIC"]},{"paramName":"calib_level","values":[3]}]}}'
if [[ ! -s "$DISCOVER_DIR/caom.json" ]]; then
  curl --fail --silent --show-error --max-time 300 --retry 3 --user-agent "$UA" \
    -H "Content-Type: application/x-www-form-urlencoded" \
    --data-urlencode "request=$request" \
    --output "$DISCOVER_DIR/caom.json.part" "https://mast.stsci.edu/api/v0/invoke"
  mv "$DISCOVER_DIR/caom.json.part" "$DISCOVER_DIR/caom.json"
fi
python3 -I -B -c 'import json,sys; d=json.load(open(sys.argv[1])); assert d["status"]=="COMPLETE" and d["data"], "bad CAOM reply"; print("caom_rows", len(d["data"]))' "$DISCOVER_DIR/caom.json"
python3 -I -B "$RECIPE_DIR/scripts/discover.py" run "$DISCOVER_DIR" "$RECIPE_DIR/sources.tsv"
