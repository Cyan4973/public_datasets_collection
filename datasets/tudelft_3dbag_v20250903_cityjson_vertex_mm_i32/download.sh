#!/usr/bin/env bash
# Fetch the pinned 3DBAG v20250903 tile index and the 640 selected CityJSON tiles.
# Every tile is checked against its pinned byte size, S3 ETag MD5, and the
# SHA-256 published in the official tile_index.fgb (cj_sha256), then the whole
# set is gzip/JSON-validated (CityJSON 2.0, scale 0.001, int32 vertices).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="tudelft_3dbag_v20250903_cityjson_vertex_mm_i32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
TILE_DIR="$DOWNLOAD_DIR/tiles"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-3dbag-download/1.0"

INDEX_URL="https://3dbag.fsn1.your-objectstorage.com/v20250903/tile_index.fgb"
INDEX_SIZE=3330872
INDEX_MD5="5ca2f53fab54f65a35a983ade4f631ca"
INDEX_SHA256="aef4d4b259692a4a5f8303187ad07dc202c2086a14186f17d8373e47d24d4fb9"
METADATA_URL="https://3dbag.fsn1.your-objectstorage.com/v20250903/metadata.json"
EXPECT_TILES=640
EXPECT_BYTES=819191221

mkdir -p "$TILE_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

fetch() {  # url target expected_size
  local url="$1" target="$2" size="$3"
  if [[ -s "$target" && "$(stat -c %s "$target")" = "$size" ]]; then
    return 0
  fi
  rm -f "$target"
  # No --compressed: the object store serves the stored gzip bytes with
  # Content-Encoding: gzip and we must keep them verbatim for the SHA-256 check.
  curl --globoff --fail --silent --show-error --location -C - \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 \
    --user-agent "$UA" --output "$target.part" "$url"
  mv "$target.part" "$target"
}

check_file() {  # target size md5 sha256
  local target="$1" size="$2" md5="$3" sha="$4"
  local actual
  actual="$(stat -c %s "$target")"
  [[ "$actual" = "$size" ]] || { echo "size mismatch $target expected=$size actual=$actual" >&2; return 1; }
  if [[ "$target" == *.gz ]]; then
    [[ "$(head -c 2 "$target" | od -An -tx1 | tr -d ' \n')" = "1f8b" ]] \
      || { echo "not a gzip payload: $target" >&2; return 1; }
  fi
  [[ "$(md5sum "$target" | awk '{print $1}')" = "$md5" ]] || { echo "MD5 mismatch $target" >&2; return 1; }
  if [[ -n "$sha" ]]; then
    [[ "$(sha256sum "$target" | awk '{print $1}')" = "$sha" ]] || { echo "SHA-256 mismatch $target" >&2; return 1; }
  fi
}

# 1. tile index (selection source) and release metadata (license evidence)
fetch "$INDEX_URL" "$DOWNLOAD_DIR/tile_index.fgb" "$INDEX_SIZE"
check_file "$DOWNLOAD_DIR/tile_index.fgb" "$INDEX_SIZE" "$INDEX_MD5" "$INDEX_SHA256"
if [[ ! -s "$DOWNLOAD_DIR/metadata.json" ]]; then
  curl --globoff --fail --silent --show-error --location --retry 5 --retry-delay 5 \
    --max-time 120 --user-agent "$UA" --output "$DOWNLOAD_DIR/metadata.json.part" "$METADATA_URL"
  mv "$DOWNLOAD_DIR/metadata.json.part" "$DOWNLOAD_DIR/metadata.json"
fi
python3 -I - "$DOWNLOAD_DIR/metadata.json" <<'PY'
import json, sys
m = json.load(open(sys.argv[1]))
ci = m["identificationInfo"]["citation"]
assert ci["edition"] == "v2025.09.03", ci
hrefs = [c["href"] for rc in m["identificationInfo"]["resourceConstraints"] for c in rc["otherConstraints"]]
assert any("creativecommons.org/licenses/by/4.0" in h for h in hrefs), hrefs
print("metadata_ok edition=%s license=%s" % (ci["edition"], hrefs))
PY
python3 -I "$RECIPE_DIR/scripts/bag3d.py" check-index \
  --fgb "$DOWNLOAD_DIR/tile_index.fgb" --sources "$RECIPE_DIR/sources.tsv"

# 2. selected tiles
count=0
bytes=0
while IFS=$'\t' read -r tile_id level size md5 sha url; do
  [[ "$tile_id" != "tile_id" ]] || continue
  target="$TILE_DIR/${tile_id//\//-}.city.json.gz"
  if [[ -s "$target" && "$(stat -c %s "$target")" = "$size" ]]; then
    :
  else
    echo "fetch tile=$tile_id bytes=$size"
    fetch "$url" "$target" "$size"
  fi
  check_file "$target" "$size" "$md5" "$sha"
  count=$((count + 1))
  bytes=$((bytes + size))
  if (( count % 50 == 0 )); then echo "progress tiles=$count bytes=$bytes"; fi
done < "$RECIPE_DIR/sources.tsv"

[[ "$count" = "$EXPECT_TILES" ]] || { echo "unexpected tile count $count" >&2; exit 1; }
[[ "$bytes" = "$EXPECT_BYTES" ]] || { echo "unexpected tile bytes $bytes" >&2; exit 1; }

# 3. semantic validation: gzip, CityJSON 2.0, transform.scale 0.001, int32 vertices
python3 -I "$RECIPE_DIR/scripts/bag3d.py" validate \
  --download-dir "$DOWNLOAD_DIR" --sources "$RECIPE_DIR/sources.tsv"

echo "[$(date -Is)] download done dataset=$DATASET_ID tiles=$count bytes=$bytes"
