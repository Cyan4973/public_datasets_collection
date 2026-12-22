#!/usr/bin/env bash
# Re-derive the pinned tile selection (sources.tsv) from the live Geobasis NRW
# LoD2 index.json: sort all tiles by name, keep tiles >= 1,000,000 bytes, take
# every 100th starting at the first. Records each tile's Apache ETag (a
# size+mtime tag, not a content hash) with one HEAD request per selected tile.
# Writes a candidate file to $DATA_DIR/discovery/<id>/sources.tsv; copy it over
# the recipe's sources.tsv only when deliberately re-pinning (sha256 values are
# carried over for unchanged names and must be re-filled for changed tiles).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="geobasis_nrw_lod2_citygml_building_vertex_easting_f64"
BASE="https://www.opengeodata.nrw.de/produkte/geobasis/3dg/lod2_gml/lod2_gml"
DISC="$DATA_ROOT/discovery/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-geobasis-nrw-lod2/1.0"

mkdir -p "$DISC" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/discover.$RUN_TS.log" "$LOG_DIR/discover.latest.log") 2>&1
echo "[$(date -Is)] discover start dataset=$DATASET_ID"

curl -fsSL --retry 5 --retry-delay 5 --max-time 300 -A "$UA" -o "$DISC/index.json.part" "$BASE/index.json"
mv "$DISC/index.json.part" "$DISC/index.json"
sha256sum "$DISC/index.json"

python3 -I "$RECIPE_DIR/scripts/nrw_lod2.py" select --index "$DISC/index.json" --out "$DISC/selection_noetag.tsv"
: > "$DISC/etags.tsv"
tail -n +2 "$DISC/selection_noetag.tsv" | while IFS=$'\t' read -r name _size _ts _etag _sha _url; do
  etag="$(curl -fsSI -L --retry 5 --retry-delay 5 --max-time 60 -A "$UA" "$BASE/$name" \
    | tr -d '\r' | awk -F': ' 'tolower($1)=="etag"{print $2}' | tail -1)"
  [[ -n "$etag" ]] || { echo "no ETag for $name" >&2; exit 1; }
  printf '%s\t%s\n' "$name" "$etag" >> "$DISC/etags.tsv"
done
python3 -I "$RECIPE_DIR/scripts/nrw_lod2.py" select --index "$DISC/index.json" --out "$DISC/sources.tsv" \
  --etags "$DISC/etags.tsv" --sources-old "$RECIPE_DIR/sources.tsv"
if cmp -s "$DISC/sources.tsv" "$RECIPE_DIR/sources.tsv"; then
  echo "pinned sources.tsv is up to date"
else
  echo "sources.tsv differs from the live listing; review: diff $RECIPE_DIR/sources.tsv $DISC/sources.tsv"
fi
echo "[$(date -Is)] discover done dataset=$DATASET_ID"
