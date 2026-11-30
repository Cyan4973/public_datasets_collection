#!/usr/bin/env bash
# Documents (and reproduces) how scripts/granules.tsv was resolved.  Metadata
# only: anonymous S3 ListObjectsV2 pages for tile N60W050 (first scene
# LC08_L1TP_*) and the small STAC item JSON of every name-level candidate.
# The result is written next to the pinned inventory for comparison; the
# pinned file itself is never overwritten.
#
# Selection rule (also enforced row-by-row by scripts/itslive_pairs.py):
#   * key under velocity_image_pair/landsatOLI/v02/N60W050/
#   * both scenes Landsat 8 OLI Collection 2 L1TP Tier 1, same WRS-2 path/row
#   * acquisition dates exactly 16 days apart (one Landsat-8 repeat cycle)
#   * STAC platform LC08, proj:code EPSG:3413, version 002, date_dt 16.0,
#     percent_valid_pixels >= 90
#   * per WRS-2 path/row keep the 2 highest percent_valid_pixels (ties: key)
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="itslive_landsat8_greenland_velocity_pair_vxvy_i16"
WORK="$DATA_ROOT/discovery/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE="https://its-live-data.s3.amazonaws.com"
PREFIX="velocity_image_pair/landsatOLI/v02/N60W050/LC08_L1TP_"
PY="$RECIPE_DIR/scripts/itslive_pairs.py"
mkdir -p "$WORK/stac" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/discover.$RUN_TS.log" "$LOG_DIR/discover.latest.log") 2>&1
echo "[$(date -Is)] discover start prefix=$PREFIX"

LISTING="$WORK/listing_nc.tsv"
: > "$LISTING"
next_marker=""
pages=0
while :; do
  if [ -n "$next_marker" ]; then
    enc="$(python3 -c 'import sys,urllib.parse;print(urllib.parse.quote(sys.argv[1],safe=""))' "$next_marker")"
    url="$BASE/?list-type=2&prefix=$PREFIX&continuation-token=$enc"
  else
    url="$BASE/?list-type=2&prefix=$PREFIX"
  fi
  next_marker="$(curl -fsS --retry 5 --retry-delay 3 --max-time 120 "$url" | python3 "$PY" parse-listing --out "$LISTING")"
  pages=$((pages + 1))
  [ $((pages % 25)) -eq 0 ] && echo "pages=$pages nc_rows=$(wc -l < "$LISTING")"
  [ -z "$next_marker" ] && break
done
echo "listing pages=$pages nc_rows=$(wc -l < "$LISTING")"

python3 "$PY" candidates --listing "$LISTING" --out "$WORK/stac_keys.txt"
while read -r key; do
  out="$WORK/stac/$(basename "$key")"
  [ -s "$out" ] || curl -fsS --retry 5 --retry-delay 3 --max-time 60 -o "$out" "$BASE/$key"
done < "$WORK/stac_keys.txt"

python3 "$PY" select --listing "$LISTING" --stac-dir "$WORK/stac" --out "$WORK/granules.discovered.tsv"
if cmp -s "$WORK/granules.discovered.tsv" "$RECIPE_DIR/scripts/granules.tsv"; then
  echo "discovered inventory is identical to the pinned scripts/granules.tsv"
else
  echo "NOTE: discovered inventory differs from the pinned scripts/granules.tsv (upstream changed?)"
  diff "$RECIPE_DIR/scripts/granules.tsv" "$WORK/granules.discovered.tsv" || true
fi
echo "[$(date -Is)] discover done"
