#!/usr/bin/env bash
# How files.tsv was resolved (2026-12-21).  Not run by the pipeline.
#  1. scrape the Apache listings l1a/disk/<yyyy>/<mm>/?F=0&P=*-muv_*.fits
#     (the P= pattern keeps the listing to the MUV files) for every month;
#  2. scripts/discover.py: per month 2020-06..2025-12, keep v13_r01 apoapse
#     MUV files without a later revision, split the month into 3 time
#     segments, and in each probe headers (2880-byte range GETs) from the
#     segment middle outward until one matches the pinned regime (binning
#     table LINEAR 0,18 linear_0074, 15x133 bins, INT_TIME 0.4 s, MCP
#     595.482 V, N_FILL 0, NAXIS3 >= 20) on an orbit not yet taken; then
#     fetch and cross-check its PDS4 label.  Header and label SHA-256 pinned.
# Scratch goes to DISCOVER_DIR (default /tmp/autocollect/<id>/discover).
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="nasa_pds_maven_iuvs_l1a_apoapse_muv_raw_dn_i32"
WORK="${DISCOVER_DIR:-/tmp/autocollect/$DATASET_ID/discover}"
BASE_URL="https://pds-atmospheres.nmsu.edu/PDS/data/PDS4/MAVEN/iuvs_raw_bundle/l1a/disk"
mkdir -p "$WORK/lst"
for y in $(seq 2020 2025); do
  for m in $(curl -fsS "$BASE_URL/$y/" | grep -o 'href="[0-9][0-9]/"' | grep -o '[0-9][0-9]'); do
    [ -s "$WORK/lst/$y$m.txt" ] && continue
    curl -fsS --retry 3 "$BASE_URL/$y/$m/?F=0&P=*-muv_*.fits" \
      | grep -o 'href="mvn_[^"]*\.fits"' | sed 's/href="//;s/"$//' > "$WORK/lst/$y$m.txt"
  done
done
python3 -I "$RECIPE_DIR/scripts/discover.py" --listings "$WORK/lst" --out "$RECIPE_DIR/files.tsv"
