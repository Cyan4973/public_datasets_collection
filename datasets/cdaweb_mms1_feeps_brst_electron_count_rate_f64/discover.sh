#!/usr/bin/env bash
# Maintenance/documentation step (not part of the download -> build -> verify
# path): list the NASA HelioCloud S3 mirror of SPDF/CDAWeb for MMS1 FEEPS burst
# L2 electron files of 2015-09 .. 2016-04 and regenerate sources.tsv with
# scripts/discover.py. Only small ListObjectsV2 pages are fetched.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${DISCOVER_WORK:-/tmp/autocollect/cdaweb_mms1_feeps_brst_electron_count_rate_f64/discover}"
BUCKET="https://gov-nasa-hdrl-data1.s3.amazonaws.com/"
PREFIX="spdf/cdaweb/data/mms/mms1/feeps/brst/l2/electron"
mkdir -p "$WORK"
rm -f "$WORK"/*.xml

for ym in 2015/09 2015/10 2015/11 2015/12 2016/01 2016/02 2016/03 2016/04; do
  next_page=""
  page=0
  while :; do
    out="$WORK/${ym/\//_}_$(printf %03d "$page").xml"
    args=(--data-urlencode "list-type=2" --data-urlencode "prefix=$PREFIX/$ym/")
    [ -n "$next_page" ] && args+=(--data-urlencode "continuation-token=$next_page")
    curl --fail --silent --show-error --get --retry 5 --retry-delay 3 --max-time 120 \
      "${args[@]}" --output "$out" "$BUCKET"
    next_page="$(python3 -I "$RECIPE_DIR/scripts/discover.py" next-token "$out")"
    page=$((page + 1))
    [ -n "$next_page" ] || break
  done
  echo "$ym pages=$page"
done

python3 -I "$RECIPE_DIR/scripts/discover.py" select "$WORK" "$RECIPE_DIR/sources.tsv"
sha256sum "$RECIPE_DIR/sources.tsv"
