#!/usr/bin/env bash
# Download the 147 pinned PrusaSlicer G-code programs (variant v0, one per
# CC BY / CC Public Domain Printables model of shards gcodes_0001..0010) from
# the Hugging Face dataset kpoc/FDM-gcodes at commit 1c53240..., by exact tar
# byte ranges, without fetching the 2.0-2.7 GB shards.
#
# 1. README.md at the pinned commit: licence-inheritance statement present.
# 2. HF tree API page: shard sizes and LFS sha256 equal shards.tsv.
# 3. metadata.jsonl bytes [0, 332500): HTTP 206 with total 191,606,821,
#    pinned size and sha256; rows of gcodes_0001..0010 only, contiguous; the
#    eligible models (licence allow-list, __v0.gcode path) re-derived from it
#    must equal selection.tsv.
# 4. For excluded-by-size members (26 over the 20 MB cap, 3 under the
#    100 kB floor): fetch only their tar header blocks and check name+size.
# 5. For each selected member: one range [first header .. end of the
#    settings.json sidecar]; check 206/Content-Range, tar header checksums,
#    member names/offsets/sizes, PrusaSlicer header and config trailer,
#    settings.json; write <shard>__<model_id>.gcode and .settings.json.
#    If selection.tsv carries a gcode_sha256, it must match.
# Re-runs skip members already present with the pinned size (and sha256);
# FORCE_DOWNLOAD=1 starts over.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_kpoc_fdm_gcodes_prusaslicer_toolpath_x_um_i32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
META_DIR="$DOWNLOAD_DIR/meta"
RANGE_DIR="$DOWNLOAD_DIR/ranges"
GCODE_DIR="$DOWNLOAD_DIR/gcode"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
TOOL="$RECIPE_DIR/scripts/fdm_tool.py"
SELECTION="$RECIPE_DIR/selection.tsv"
SHARDS="$RECIPE_DIR/shards.tsv"
META_PREFIX_BYTES=332500
META_PREFIX_SHA256="ae8dc56f25aa62e61d584267d48441815dd14cead2bd489c7956e5276d1c4068"
EXPECTED_SELECTED=147
# shellcheck source=scripts/fetch_lib.sh
source "$RECIPE_DIR/scripts/fetch_lib.sh"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
  rm -rf "$META_DIR" "$RANGE_DIR" "$GCODE_DIR"
fi
mkdir -p "$META_DIR" "$RANGE_DIR" "$GCODE_DIR"

# 1-2. Licence statement and shard inventory at the pinned commit.
fdm_curl_get "$FDM_BASE/README.md" "$META_DIR/README.md" 1000000
fdm_curl_get "$FDM_TREE_URL" "$META_DIR/tree_data.json" 5000000
python3 "$TOOL" check-api --tree "$META_DIR/tree_data.json" --shards "$SHARDS" --readme "$META_DIR/README.md"

declare -A SHARD_SIZE
while IFS=$'\t' read -r shard size _lfs; do
  SHARD_SIZE["$shard"]="$size"
done < <(tail -n +2 "$SHARDS")

# 3. Metadata prefix covering exactly the rows of gcodes_0001..0010.
META_OUT="$META_DIR/metadata_prefix.jsonl"
if [ -s "$META_OUT" ] && [ "$(sha256sum "$META_OUT" | cut -d' ' -f1)" = "$META_PREFIX_SHA256" ]; then
  echo "cache_hit metadata_prefix.jsonl"
else
  fdm_curl_range "$FDM_BASE/metadata.jsonl" 0 "$((META_PREFIX_BYTES - 1))" "$META_OUT" "$META_DIR/metadata_prefix.headers"
  python3 "$TOOL" check-range --headers "$META_DIR/metadata_prefix.headers" --file "$META_OUT" \
    --start 0 --end "$((META_PREFIX_BYTES - 1))" --total "$FDM_META_TOTAL"
fi
python3 "$TOOL" check-meta --meta "$META_OUT" --size "$META_PREFIX_BYTES" --sha256 "$META_PREFIX_SHA256" \
  --selection "$SELECTION" --first "$FDM_FIRST_SHARD" --last "$FDM_LAST_SHARD"

# 4. Header-only confirmation of the members excluded by the size window.
checked=0
while IFS=$'\t' read -r shard _mid status _lic _url member hoff doff size _rest; do
  case "$status" in over_size_cap|under_size_floor) ;; *) continue ;; esac
  hfile="$RANGE_DIR/header.bin"
  fdm_curl_range "$(fdm_shard_url "$shard")" "$hoff" "$((doff - 1))" "$hfile" "$RANGE_DIR/header.headers"
  python3 "$TOOL" check-range --headers "$RANGE_DIR/header.headers" --file "$hfile" \
    --start "$hoff" --end "$((doff - 1))" --total "${SHARD_SIZE[$shard]}"
  python3 "$TOOL" check-header --file "$hfile" --member "$member" --header-offset "$hoff" \
    --data-offset "$doff" --size "$size"
  checked=$((checked + 1))
done < <(tail -n +2 "$SELECTION")
rm -f "$RANGE_DIR/header.bin" "$RANGE_DIR/header.headers"
echo "size_window_headers_checked=$checked"

# 5. Selected members.
python3 "$TOOL" prune --selection "$SELECTION" --out-dir "$GCODE_DIR"
fetched=0
cached=0
while IFS=$'\t' read -r shard mid status _lic _url member hoff _doff size _smember _sdoff ssize rend gsha; do
  [ "$status" = "selected" ] || continue
  [ "$gsha" = "-" ] && gsha=""
  stem="${shard%.tar}__$mid"
  g="$GCODE_DIR/$stem.gcode"
  s="$GCODE_DIR/$stem.settings.json"
  if [ -s "$g" ] && [ -s "$s" ] && [ "$(stat -c %s "$g")" = "$size" ] && [ "$(stat -c %s "$s")" = "$ssize" ]; then
    if [ -z "$gsha" ] || [ "$(sha256sum "$g" | cut -d' ' -f1)" = "$gsha" ]; then
      cached=$((cached + 1))
      continue
    fi
  fi
  rfile="$RANGE_DIR/$stem.range"
  fdm_curl_range "$(fdm_shard_url "$shard")" "$hoff" "$rend" "$rfile" "$rfile.headers"
  python3 "$TOOL" check-range --headers "$rfile.headers" --file "$rfile" \
    --start "$hoff" --end "$rend" --total "${SHARD_SIZE[$shard]}"
  python3 "$TOOL" extract --selection "$SELECTION" --member "$member" --range-file "$rfile" --out-dir "$GCODE_DIR"
  rm -f "$rfile" "$rfile.headers"
  fetched=$((fetched + 1))
done < <(tail -n +2 "$SELECTION")
rmdir "$RANGE_DIR" 2>/dev/null || true
echo "members fetched=$fetched cached=$cached"

python3 "$TOOL" final-check --selection "$SELECTION" --out-dir "$GCODE_DIR"
count="$(find "$GCODE_DIR" -maxdepth 1 -name '*.gcode' | wc -l | tr -d ' ')"
if [ "$count" != "$EXPECTED_SELECTED" ]; then
  echo "FATAL: expected $EXPECTED_SELECTED G-code members, found $count" >&2
  exit 1
fi
du -sb "$DOWNLOAD_DIR" | awk '{print "download_dir_bytes=" $1}'
echo "[$(date -Is)] download done dataset=$DATASET_ID"
