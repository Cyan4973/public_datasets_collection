#!/usr/bin/env bash
# Documents how sources.tsv was produced (2026-12-16). Not part of the
# acceptance path. It fetches tile_index.fgb (3.3 MB), derives the 640-tile
# selection, and sends one HEAD request per tile to record Content-Length
# and ETag (MD5). It writes $DATA_DIR/discovery/<id>/sources.tsv for diffing
# against the committed sources.tsv.
set -euo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="tudelft_3dbag_v20250903_cityjson_vertex_mm_i32"
OUT="$DATA_ROOT/discovery/$DATASET_ID"
mkdir -p "$OUT"
curl -fsSL -o "$OUT/tile_index.fgb" https://3dbag.fsn1.your-objectstorage.com/v20250903/tile_index.fgb
python3 -I "$RECIPE_DIR/scripts/bag3d.py" select --fgb "$OUT/tile_index.fgb" > "$OUT/select.tsv"
printf 'tile_id\tlevel\tsize_bytes\tetag_md5\tsha256\turl\n' > "$OUT/sources.tsv"
tail -n +2 "$OUT/select.tsv" | while IFS=$'\t' read -r tile_id level sha url; do
  hdr="$(curl -fsSI --max-time 60 "$url" | tr -d '\r')"
  size="$(printf '%s\n' "$hdr" | awk 'tolower($1)=="content-length:"{s=$2} END{print s}')"
  etag="$(printf '%s\n' "$hdr" | awk 'tolower($1)=="etag:"{e=$2} END{print e}' | tr -d '"')"
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$tile_id" "$level" "$size" "$etag" "$sha" "$url" >> "$OUT/sources.tsv"
done
echo "wrote $OUT/sources.tsv"
