#!/usr/bin/env bash
# Documents how sources.tsv was resolved (metadata probes only; never fetches whole files).
#  1. MAST Mast.Caom.Filtered: PUBLIC science HST WFC3/UVIS observations, filters F606W/F814W,
#     t_min 2009-01-01 .. 2025-12-31 -> caom.json
#  2. scripts/discover.py: per calendar year the associations in sha256 order (one per proposal),
#     the asn table from the anonymous MAST bucket, the first EXP-DTH member, a range-read header
#     walk of its _flt.fits (PRIMARY, SCI/ERR/DQ x 2 chips), 64-row DQ stripes for the CR-flag
#     state, and S3 version-id pinning; writes sources.tsv.
# Scratch goes to $DISCOVER_DIR (default /tmp/autocollect/<id>/discover), not into the recipe.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="mast_hst_wfc3_uvis_flt_dq_bitfield_u16"
DISCOVER_DIR="${DISCOVER_DIR:-/tmp/autocollect/$DATASET_ID/discover}"
UA="openzl-public-datasets-hst-wfc3-uvis-flt-dq/1.0"
mkdir -p "$DISCOVER_DIR"

request='{"service":"Mast.Caom.Filtered","format":"json","params":{"columns":"obs_id,proposal_id,filters,t_exptime,t_min,dataRights,intentType","filters":[{"paramName":"obs_collection","values":["HST"]},{"paramName":"instrument_name","values":["WFC3/UVIS"]},{"paramName":"filters","values":["F606W","F814W"]},{"paramName":"dataRights","values":["PUBLIC"]},{"paramName":"intentType","values":["science"]},{"paramName":"t_min","values":[{"min":54832,"max":61040}]}]}}'
if [[ ! -s "$DISCOVER_DIR/caom.json" ]]; then
  curl --fail --silent --show-error --max-time 300 --retry 3 --user-agent "$UA" \
    -H "Content-Type: application/x-www-form-urlencoded" \
    --data-urlencode "request=$request" \
    --output "$DISCOVER_DIR/caom.json.part" "https://mast.stsci.edu/api/v0/invoke"
  mv "$DISCOVER_DIR/caom.json.part" "$DISCOVER_DIR/caom.json"
fi
python3 -I -c 'import json,sys; d=json.load(open(sys.argv[1])); assert d["status"]=="COMPLETE" and d["data"], "bad CAOM reply"; print("caom_rows", len(d["data"]))' "$DISCOVER_DIR/caom.json"
python3 -I "$RECIPE_DIR/scripts/discover.py" run "$DISCOVER_DIR" "$RECIPE_DIR/sources.tsv"
