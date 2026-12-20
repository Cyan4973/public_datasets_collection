#!/usr/bin/env bash
# Download the 30 pinned CEMS/JRC GloFAS flood hazard v2.1.2 RP100 raw water
# depth tiles listed in sources.tsv (282,576,932 bytes), the matching 30
# Permanent_WaterBodies masks listed in sources_pwb.tsv (20,797,784 bytes; used
# only to drop the pixels the publisher patched with a constant 1.000 m), and
# the publisher's README.txt, copyright.txt, CHANGELOG.txt and
# tile_extents.geojson, from the JRC open-data server (anonymous HTTPS).
#
# Not fetched: *_reclass.tif, other return periods, Spurious_Depths/, and
# Permanent_WaterBodies tiles outside the plan.
#
# Per file (depth tile or mask):
#   - if the final file exists and passes the semantic check -> cache hit;
#   - HEAD must still report the pinned Content-Length and ETag (the publisher
#     regenerated mosaics in 2025-11 and 2026-01; drift is fatal);
#   - resumable transfer into <file>.part (curl -C -, stall-based abort via
#     --speed-limit/--speed-time, no --max-time);
#   - semantic check (scripts/glofas_depth.py check-file --kind depth|mask):
#     pinned size, pinned SHA-256 of the first 24,576 header bytes, classic LE
#     GeoTIFF 11999x11999 Deflate 256x256 tiles (depth: float32, GDAL_NODATA
#     -9999, every block inflates to 262,144 bytes, at least one valid block;
#     mask: uint8, GDAL_NODATA 255, every block inflates to 65,536 bytes and
#     holds only 0/1/255), pinned stored-block count and bytes, and the full-file
#     SHA-256 when pinned in the plan.
# SHA-256 receipts go to downloads/<id>/download_receipts.tsv (depth) and
# download_receipts_pwb.tsv (masks); build.sh and verify.sh re-check them.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="jrc_glofas_flood_hazard_rp100_water_depth_f32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
TILE_DIR="$DOWNLOAD_DIR/RP100"
MASK_DIR="$DOWNLOAD_DIR/Permanent_WaterBodies"
DOC_DIR="$DOWNLOAD_DIR/docs"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE="https://jeodpp.jrc.ec.europa.eu/ftp/jrc-opendata/CEMS-GLOFAS/flood_hazard"
UA="openzl-public-datasets/1.0 ($DATASET_ID)"
TOOL="$RECIPE_DIR/scripts/glofas_depth.py"
PLAN="$RECIPE_DIR/sources.tsv"
PLAN_PWB="$RECIPE_DIR/sources_pwb.tsv"
EXPECTED_TILES=30
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$TILE_DIR" "$MASK_DIR" "$DOC_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$TOOL" selftest

# ---- publisher documentation and rights evidence (small files) -------------
for f in README.txt copyright.txt CHANGELOG.txt tile_extents.geojson; do
  curl -fsSL --retry 5 --retry-all-errors --retry-delay 5 --connect-timeout 30 --max-time 300 \
    -A "$UA" -o "$DOC_DIR/$f.part" "$BASE/$f"
  mv "$DOC_DIR/$f.part" "$DOC_DIR/$f"
done
python3 -I "$TOOL" check-docs --recipe-dir "$RECIPE_DIR" --dir "$DOC_DIR"

for p in "$PLAN" "$PLAN_PWB"; do
  n_plan="$(awk -F'\t' 'NR>1 && NF>1' "$p" | wc -l | tr -d ' ')"
  if [ "$n_plan" -ne "$EXPECTED_TILES" ]; then
    echo "FATAL: $(basename "$p") has $n_plan tiles, expected $EXPECTED_TILES" >&2
    exit 1
  fi
done

fetched=0
cached=0
# fetch_one KIND TILE_ID FILE URL SIZE ETAG DEST_DIR
fetch_one() {
  local kind="$1" tile_id="$2" file="$3" url="$4" size="$5" etag="$6" dir="$7"
  local dest="$dir/$file" part="$dir/$file.part" hdrs got_size got_etag ok attempt have
  if [ -f "$dest" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ] \
      && python3 -I "$TOOL" check-file --kind "$kind" --recipe-dir "$RECIPE_DIR" --tile "$tile_id" --file "$dest" > /dev/null 2>&1; then
    cached=$((cached + 1))
    echo "cache_hit $kind=$tile_id"
    return 0
  fi
  rm -f "$dest"
  hdrs="$(curl -fsSI -L --retry 5 --retry-all-errors --retry-delay 5 --connect-timeout 30 --max-time 60 \
      -A "$UA" "$url" | tr -d '\r')"
  got_size="$(printf '%s\n' "$hdrs" | awk 'tolower($1)=="content-length:" {v=$2} END {print v}')"
  got_etag="$(printf '%s\n' "$hdrs" | awk 'tolower($1)=="etag:" {v=$2} END {print v}')"
  if [ "$got_size" != "$size" ] || [ "$got_etag" != "$etag" ]; then
    echo "FATAL: upstream drift for $kind $tile_id: size=$got_size etag=$got_etag pinned size=$size etag=$etag" >&2
    exit 1
  fi
  ok=0
  for attempt in 1 2 3; do
    have=0
    [ -f "$part" ] && have="$(stat -c %s "$part")"
    if [ "$have" -gt "$size" ]; then rm -f "$part"; have=0; fi
    if [ "$have" -lt "$size" ]; then
      curl -fL -C - --retry 10 --retry-all-errors --retry-delay 5 --connect-timeout 30 \
        --speed-limit 1024 --speed-time 120 -A "$UA" -o "$part" "$url" \
        || { echo "WARN: transfer attempt $attempt failed $kind=$tile_id" >&2; sleep 10; continue; }
    fi
    if python3 -I "$TOOL" check-file --kind "$kind" --recipe-dir "$RECIPE_DIR" --tile "$tile_id" --file "$part"; then
      mv "$part" "$dest"
      ok=1
      break
    fi
    echo "WARN: semantic check failed $kind=$tile_id attempt=$attempt; refetching from scratch" >&2
    rm -f "$part"
  done
  if [ "$ok" != "1" ]; then
    echo "FATAL: could not obtain a valid copy of $file (rerun to resume)" >&2
    exit 1
  fi
  fetched=$((fetched + 1))
  echo "validated $kind=$tile_id bytes=$size"
}

# ---- depth tiles ---------------------------------------------------------------
while IFS=$'\t' read -r -u 3 order tile_id file url size etag last_modified nonempty block_bytes header_sha est_valid est_one sha; do
  [ "$order" = "order" ] && continue
  [ -n "$tile_id" ] || continue
  [ "$url" = "$BASE/RP100/${tile_id}_RP100_depth.tif" ] || { echo "FATAL: unexpected URL for $tile_id: $url" >&2; exit 1; }
  [ "$file" = "${tile_id}_RP100_depth.tif" ] || { echo "FATAL: bad file name $file" >&2; exit 1; }
  fetch_one depth "$tile_id" "$file" "$url" "$size" "$etag" "$TILE_DIR"
done 3< "$PLAN"

# ---- permanent water body masks --------------------------------------------------
while IFS=$'\t' read -r -u 3 order tile_id file url size etag last_modified nonempty block_bytes header_sha sha; do
  [ "$order" = "order" ] && continue
  [ -n "$tile_id" ] || continue
  [ "$url" = "$BASE/Permanent_WaterBodies/${tile_id}_permanent_water.tif" ] || { echo "FATAL: unexpected URL for $tile_id: $url" >&2; exit 1; }
  [ "$file" = "${tile_id}_permanent_water.tif" ] || { echo "FATAL: bad file name $file" >&2; exit 1; }
  fetch_one mask "$tile_id" "$file" "$url" "$size" "$etag" "$MASK_DIR"
done 3< "$PLAN_PWB"

# ---- receipts ------------------------------------------------------------------
# write_receipts PLAN DIR RECEIPTS GLOB   (tile_id = col 2, file = col 3, size = col 5, sha256 = last col)
write_receipts() {
  local plan="$1" dir="$2" receipts="$3" glob="$4" count=0 total=0 tile_id file size sha actual present on_disk
  printf 'tile_id\tfile\tsize_bytes\tsha256\n' > "$receipts.tmp"
  while IFS=$'\t' read -r -u 4 -a f; do
    [ "${f[0]}" = "order" ] && continue
    [ -n "${f[1]:-}" ] || continue
    tile_id="${f[1]}"; file="${f[2]}"; size="${f[4]}"; sha="${f[${#f[@]}-1]}"
    actual="$(sha256sum "$dir/$file" | cut -d' ' -f1)"
    if [ -n "$sha" ] && [ "$sha" != "-" ] && [ "$sha" != "$actual" ]; then
      echo "FATAL: $file sha256 $actual != pinned $sha" >&2
      exit 1
    fi
    printf '%s\t%s\t%s\t%s\n' "$tile_id" "$file" "$size" "$actual" >> "$receipts.tmp"
    count=$((count + 1))
    total=$((total + size))
  done 4< "$plan"
  mv "$receipts.tmp" "$receipts"
  present="$(find "$dir" -maxdepth 1 -type f -name "$glob" | wc -l | tr -d ' ')"
  on_disk="$(find "$dir" -maxdepth 1 -type f -name "$glob" -printf '%s\n' | awk '{s += $1} END {print s + 0}')"
  if [ "$present" -ne "$count" ] || [ "$on_disk" -ne "$total" ]; then
    echo "FATAL: expected $count files / $total bytes in $dir, found $present / $on_disk" >&2
    exit 1
  fi
  echo "receipts $(basename "$receipts") files=$count bytes=$total"
}
write_receipts "$PLAN" "$TILE_DIR" "$DOWNLOAD_DIR/download_receipts.tsv" '*_RP100_depth.tif'
write_receipts "$PLAN_PWB" "$MASK_DIR" "$DOWNLOAD_DIR/download_receipts_pwb.tsv" '*_permanent_water.tif'
echo "[$(date -Is)] download done dataset=$DATASET_ID fetched=$fetched cached=$cached"
