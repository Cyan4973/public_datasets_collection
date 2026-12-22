#!/usr/bin/env bash
# Download the 214 pinned Geobasis NRW LoD2 CityGML tiles listed in sources.tsv.
# 1. fetch the live index.json and fail with a clear "republished" message if
#    any pinned tile's size or timestamp changed;
# 2. fetch each tile resumably into <name>.part, check the exact byte size, the
#    CityGML CityModel root / closing tag / CRS, and the pinned sha256 (when
#    pinned), then rename;
# 3. write a sha256 ledger of every accepted tile (tile_sha256.tsv).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="geobasis_nrw_lod2_citygml_building_vertex_easting_f64"
BASE="https://www.opengeodata.nrw.de/produkte/geobasis/3dg/lod2_gml/lod2_gml"
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
TILE_DIR="$DL_DIR/tiles"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-geobasis-nrw-lod2/1.0"
PY="python3 -I $RECIPE_DIR/scripts/nrw_lod2.py"
EXPECTED_TILES=214
EXPECTED_BYTES=2236469123

mkdir -p "$TILE_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# 1. live listing (small JSON, about 3.3 MB)
curl -fsSL --retry 5 --retry-delay 5 --max-time 300 -A "$UA" -o "$DL_DIR/index.json.part" "$BASE/index.json"
python3 -I -c 'import json,sys; json.load(open(sys.argv[1]))' "$DL_DIR/index.json.part" \
  || { echo "index.json is not valid JSON" >&2; exit 1; }
mv "$DL_DIR/index.json.part" "$DL_DIR/index.json"
$PY check-live --index "$DL_DIR/index.json" --sources "$RECIPE_DIR/sources.tsv"

# 2. tiles
count=0
bytes=0
# Read with a non-whitespace delimiter (US, 0x1f): with IFS=$'\t' bash collapses
# consecutive tabs, so an empty sha256 column would shift the URL into $sha.
while IFS=$'\037' read -r name size ts etag sha url; do
  [[ "$name" != "name" ]] || continue
  [[ "$url" == https://* && "$size" =~ ^[0-9]+$ ]] || { echo "malformed sources.tsv row for $name" >&2; exit 1; }
  target="$TILE_DIR/$name"
  part="$target.part"
  if [[ -f "$target" && "$(stat -c %s "$target")" == "$size" ]]; then
    echo "cache_hit $name bytes=$size"
  else
    rm -f "$target"
    if [[ -f "$part" && "$(stat -c %s "$part")" -gt "$size" ]]; then
      echo "discarding oversized partial $part"
      rm -f "$part"
    fi
    attempt=0
    while [[ ! -f "$part" || "$(stat -c %s "$part")" -lt "$size" ]]; do
      attempt=$((attempt + 1))
      if (( attempt > 6 )); then
        echo "giving up on $name after 6 attempts" >&2
        exit 1
      fi
      echo "fetch $name bytes=$size attempt=$attempt"
      curl -fL -C - --retry 10 --retry-delay 5 --speed-limit 1024 --speed-time 120 \
        -sS -A "$UA" -o "$part" "$url" </dev/null || { echo "curl exit $? for $name; retrying"; sleep 10; }
    done
    actual="$(stat -c %s "$part")"
    if [[ "$actual" != "$size" ]]; then
      rm -f "$part"
      echo "SIZE MISMATCH $name: got $actual bytes, pinned $size (timestamp $ts, ETag $etag)." \
        "Geobasis NRW has probably republished this tile; re-run discover.sh to re-pin sources.tsv." >&2
      exit 1
    fi
    $PY check-tile --file "$part" </dev/null || { rm -f "$part"; echo "rejected payload $name" >&2; exit 1; }
    mv "$part" "$target"
  fi
  if [[ -n "$sha" ]]; then
    got="$(sha256sum "$target" | awk '{print $1}')"
    if [[ "$got" != "$sha" ]]; then
      echo "SHA-256 MISMATCH $name: got $got, pinned $sha (size $size unchanged)." \
        "Geobasis NRW has probably republished this tile in place; re-run discover.sh and re-pin." >&2
      exit 1
    fi
  fi
  count=$((count + 1))
  bytes=$((bytes + size))
done < <(tr '\t' '\037' < "$RECIPE_DIR/sources.tsv")

[[ "$count" == "$EXPECTED_TILES" ]] || { echo "unexpected tile count $count" >&2; exit 1; }
[[ "$bytes" == "$EXPECTED_BYTES" ]] || { echo "unexpected tile bytes $bytes" >&2; exit 1; }

# 3. ledger of content hashes (used by build/verify for tiles whose sha256 is not yet pinned)
( cd "$TILE_DIR" && sha256sum LoD2_*.gml ) | awk '{print $2 "\t" $1}' > "$DL_DIR/tile_sha256.tsv.tmp"
mv "$DL_DIR/tile_sha256.tsv.tmp" "$DL_DIR/tile_sha256.tsv"
echo "[$(date -Is)] download done dataset=$DATASET_ID tiles=$count bytes=$bytes"
