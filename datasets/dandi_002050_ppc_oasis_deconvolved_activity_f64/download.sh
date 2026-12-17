#!/usr/bin/env bash
# Range-fetch, from all 39 pinned NWB sessions of the published DANDI:002050
# version 0.261105.1344, the HDF5 metadata blocks needed to locate
# /processing/ophys/Deconvolved/Deconvolved/data plus only the deflate chunks of
# its column block 0 (columns 0-63, every row chunk). Never fetches whole
# 0.5-3.1 GB NWB files.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dandi_002050_ppc_oasis_deconvolved_activity_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
API="https://api.dandiarchive.org/api/dandisets/002050/versions/0.261105.1344"
MAX_META_ROUNDS=40
EXPECTED_CHUNKS="$(tail -n +2 "$RECIPE_DIR/chunks.tsv" | wc -l)"
EXPECTED_CHUNK_BYTES="$(awk -F'\t' 'NR>1{s+=$4} END{print s}' "$RECIPE_DIR/chunks.tsv")"

mkdir -p "$DOWNLOAD_DIR/metadata" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# shellcheck source=scripts/range_lib.sh
source "$RECIPE_DIR/scripts/range_lib.sh"
export PYTHONDONTWRITEBYTECODE=1
TOOL=(python3 -I "$RECIPE_DIR/scripts/ppc_deconv.py")

python3 -I "$RECIPE_DIR/scripts/selftest.py"

# 1. Live license, access status, asset listing and per-asset identity
#    (published, immutable version).
fetch_small "$API/" "$DOWNLOAD_DIR/metadata/dandiset_version.json" 2000000
fetch_small "$API/assets/?page_size=1000&order=path" "$DOWNLOAD_DIR/metadata/assets_listing.json" 5000000
for asset_id in $(tail -n +2 "$RECIPE_DIR/sessions.tsv" | cut -f4); do
  fetch_small "$API/assets/$asset_id/" "$DOWNLOAD_DIR/metadata/asset_$asset_id.json" 1000000
done
"${TOOL[@]}" check-metadata --download-dir "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"

# 2. HDF5 metadata: the pinned 64 KiB blocks that the superblock -> /identifier
#    -> Deconvolved/data (+ its whole chunk B-tree) -> PlaneSegmentation
#    iscell / paper_neuron_index walk reads. meta-plan reports any block still
#    missing (pinned first, then whatever the walk needs); normally one round.
complete=0
for round in $(seq 1 "$MAX_META_ROUNDS"); do
  set +e
  "${TOOL[@]}" meta-plan --download-dir "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"
  status=$?
  set -e
  if [ "$status" = 0 ]; then
    complete=1
    break
  fi
  [ "$status" = 3 ] || exit "$status"
  echo "metadata round=$round"
  while IFS=$'\t' read -r asset_id block start end url total etag; do
    [ "$asset_id" != "asset_id" ] || continue
    fetch_range "$url" "$start" "$end" \
      "$DOWNLOAD_DIR/sessions/$asset_id/meta/blk_$(printf '%06d' "$block").bin" "$total" "$etag"
  done < "$DOWNLOAD_DIR/block_requests.tsv"
done
[ "$complete" = 1 ] || die "HDF5 metadata did not resolve within $MAX_META_ROUNDS rounds"

# 3. One exact byte range per column-block-0 row chunk (meta-plan already
#    re-derived every address/size from the chunk B-tree and matched chunks.tsv).
n=0
while IFS=$'\t' read -r asset_id _row start end _length url total etag local_path; do
  [ "$asset_id" != "asset_id" ] || continue
  fetch_range "$url" "$start" "$end" "$DOWNLOAD_DIR/$local_path" "$total" "$etag"
  n=$((n + 1))
done < "$DOWNLOAD_DIR/chunk_ranges.tsv"
[ "$n" = "$EXPECTED_CHUNKS" ] || die "fetched $n chunk ranges, expected $EXPECTED_CHUNKS"

# 4. Semantic validation: every chunk inflates to exactly one full
#    [2000 x 64] float64 chunk, each session's selected columns hold positive
#    activity; SHA-256 per chunk recorded in inventory.tsv.
"${TOOL[@]}" inventory --download-dir "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"
chunk_bytes="$(awk -F'\t' 'NR>1{s+=$3} END{print s}' "$DOWNLOAD_DIR/inventory.tsv")"
[ "$chunk_bytes" = "$EXPECTED_CHUNK_BYTES" ] || die "chunk bytes $chunk_bytes != $EXPECTED_CHUNK_BYTES"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
