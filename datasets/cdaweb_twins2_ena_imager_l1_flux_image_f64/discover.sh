#!/usr/bin/env bash
# Author-time helper (not part of download/build/verify): list the TWINS-2
# L1 imager holdings on the NASA HelioCloud public bucket, one ListObjectsV2
# page per year, and regenerate sources.tsv with the deterministic selection
# rule of scripts/discover.py. Output goes to a scratch directory; copy the TSV
# over sources.tsv and re-pin its SHA-256 in download.sh / scripts/twins.py
# only on purpose.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${1:-/tmp/autocollect/cdaweb_twins2_ena_imager_l1_flux_image_f64/discover}"
BUCKET="https://gov-nasa-hdrl-data1.s3.amazonaws.com/"
mkdir -p "$WORK"
for year in 2008 2009 2010 2011 2012 2013 2014 2015 2016; do
  curl --fail --silent --show-error --retry 5 --max-time 120 \
    --output "$WORK/list_$year.xml" \
    "${BUCKET}?list-type=2&prefix=spdf/cdaweb/data/twins/twins2/imager/$year/"
done
# 2007 and 2017+ hold no TWINS-2 imager files (checked 2026-12-21).
python3 -I "$RECIPE_DIR/scripts/discover.py" "$WORK" "$WORK/sources.tsv"
echo "wrote $WORK/sources.tsv"
