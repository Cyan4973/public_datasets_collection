#!/usr/bin/env bash
# Maintainer tool (not part of download/build/verify): re-derive files.tsv from
# the upstream monthly Apache listings.  Metadata only: 64 listing pages plus
# one HTTP HEAD per selected file.  Applies the weekly selection rule in
# scripts/sgps_sac.py (every 7th UTC day from 2020-01-01 through 2025-04-07,
# no substitution for unlisted days, highest product version if several are
# listed), pins each file's Content-Length, and keeps any SHA-256 already
# pinned in files.tsv when the size is unchanged.
#
# Usage: bash discover.sh [WORK_DIR]   (default /tmp/autocollect/<id>/discover)
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="noaa_ncei_goes16_seiss_sgps_l1b_solar_array_current_dn_u16"
WORK="${1:-/tmp/autocollect/$DATASET_ID/discover}"
PY="$RECIPE_DIR/scripts/sgps_sac.py"
BASE_URL="https://data.ngdc.noaa.gov/platforms/solar-space-observing-satellites/goes/goes16/l1b/seis-l1b-sgps"
UA="openzl-public-datasets-goes16-sgps/1.0"
mkdir -p "$WORK/listings"

for key in $(python3 "$PY" months); do
  curl --fail --silent --show-error --location --max-time 120 --retry 5 --retry-delay 5 \
    --user-agent "$UA" -o "$WORK/listings/$key.html" "$BASE_URL/${key:0:4}/${key:4:2}/"
done
python3 "$PY" select --listings "$WORK/listings" --output "$WORK/selected.tsv"

: > "$WORK/heads.tsv"
tail -n +2 "$WORK/selected.tsv" | while IFS=$'\t' read -r date name; do
  stamp="${date//-/}"
  size="$(curl --fail --silent --show-error --location --head --max-time 60 --retry 5 --user-agent "$UA" \
    "$BASE_URL/${stamp:0:4}/${stamp:4:2}/$name" | tr -d '\r' | awk -F': ' 'tolower($1)=="content-length"{v=$2} END{print v}')"
  [ -n "$size" ] || { echo "FATAL: no Content-Length for $name" >&2; exit 1; }
  printf '%s\t%s\n' "$name" "$size" >> "$WORK/heads.tsv"
done
python3 "$PY" write-inventory --selected "$WORK/selected.tsv" --heads "$WORK/heads.tsv" \
  --inventory "$RECIPE_DIR/files.tsv"
