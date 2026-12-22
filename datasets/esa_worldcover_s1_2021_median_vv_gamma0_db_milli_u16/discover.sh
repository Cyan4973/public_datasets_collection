#!/usr/bin/env bash
# Documentation helper (not part of the download/build path): shows how
# scripts/tiles.tsv was resolved on 2026-12-21.  For every pinned tile it does
# a HEAD (object size, multipart ETag) and a 128 KiB header range GET, then
# prints the header sha256 and the IFD-2 span re-derived from the TIFF tile
# table (first leader .. last trailer) next to the pinned values.  ~5 MB of
# traffic; writes only under $DATA_DIR/logs/<id>/discover/.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="esa_worldcover_s1_2021_median_vv_gamma0_db_milli_u16"
OUT="$DATA_ROOT/logs/$DATASET_ID/discover"
BASE_URL="https://esa-worldcover-s1.s3.eu-central-1.amazonaws.com/vvvhratio/2021"
export PYTHONDONTWRITEBYTECODE=1
mkdir -p "$OUT"

# Tile population: the 2021 prefix has one sub-prefix per latitude band.
curl -fsS --max-time 60 "https://esa-worldcover-s1.s3.eu-central-1.amazonaws.com/?list-type=2&prefix=vvvhratio/2021/&delimiter=/" \
  -o "$OUT/listing_2021_prefixes.xml"
echo "latitude prefixes: $(grep -o '<Prefix>vvvhratio/2021/[^<]*</Prefix>' "$OUT/listing_2021_prefixes.xml" | wc -l)"

tail -n +2 "$RECIPE_DIR/scripts/tiles.tsv" | while IFS=$'\t' read -r tile region size etag hsha sstart send sbytes ssha; do
  url="$BASE_URL/${tile:0:3}/ESA_WorldCover_10m_2021_v200_${tile}_S1VVVHratio.tif"
  head="$(curl -fsSI --max-time 60 "$url" | tr -d '\r' | awk -F': ' 'tolower($1)=="content-length"{l=$2} tolower($1)=="etag"{e=$2} END{print l, e}')"
  curl -fsS --max-time 120 -r 0-131071 -o "$OUT/$tile.hdr" "$url" < /dev/null
  python3 -I -B - "$OUT/$tile.hdr" "$RECIPE_DIR/scripts" <<'PY'
import hashlib, sys
sys.path.insert(0, sys.argv[2])
import wcs1
buf = open(sys.argv[1], "rb").read()
t2 = wcs1.read_ifds_a(buf)[wcs1.OVR]
o, c = t2[324], t2[325]
print("   header_sha256", hashlib.sha256(buf).hexdigest(), "ifd2", t2[256][0], "x", t2[257][0],
      "span", o[0] - 4, o[-1] + c[-1] + 4, "gaps", sorted({o[k + 1] - o[k] - c[k] for k in range(len(o) - 1)}))
PY
  echo "$tile $region live=[$head] pinned=[$size \"$etag\"] pinned_span=$sstart-$send"
done
