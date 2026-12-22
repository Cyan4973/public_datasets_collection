#!/usr/bin/env bash
# Range-fetch, from the 11 pinned session NWB files of the published DANDI:000718
# version 0.261122.2159 that hold an OnePhotonSeries, the HDF5 metadata blocks
# needed to locate /acquisition/OnePhotonSeries/data and walk its whole chunk
# B-tree, plus only the 6 deflate chunks of the pinned block (chunk indices
# 100-105 = frames 2700-2861, [27, 608, 608] each, ~41-43 MB per session).
# Every request goes to https://api.dandiarchive.org/api/assets/<id>/download/
# with -L, so the expiring presigned S3 URL is re-resolved on each call.
# Never fetches whole 2.1-4.7 GB NWB files, the .wmv videos or Week.nwb.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dandi_000718_miniscope_v4_onephoton_raw_frames_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
API="https://api.dandiarchive.org/api/dandisets/000718/versions/0.261122.2159"
MAX_META_ROUNDS=40
EXPECTED_CHUNKS="$(tail -n +2 "$RECIPE_DIR/chunks.tsv" | wc -l)"
EXPECTED_CHUNK_BYTES="$(awk -F'\t' 'NR>1{s+=$5} END{print s}' "$RECIPE_DIR/chunks.tsv")"

mkdir -p "$DOWNLOAD_DIR/metadata" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# shellcheck source=scripts/range_lib.sh
source "$RECIPE_DIR/scripts/range_lib.sh"
export PYTHONDONTWRITEBYTECODE=1
TOOL=(python3 -I "$RECIPE_DIR/scripts/miniscope.py")

python3 -I "$RECIPE_DIR/scripts/selftest.py"

# 1. Live license, access status, file count and per-asset identity of the
#    pinned sessions (published, immutable version).
fetch_small "$API/" "$DOWNLOAD_DIR/metadata/dandiset_version.json" 5000000
for asset_id in $(tail -n +2 "$RECIPE_DIR/sessions.tsv" | cut -f4); do
  fetch_small "$API/assets/$asset_id/" "$DOWNLOAD_DIR/metadata/asset_$asset_id.json" 1000000
done
"${TOOL[@]}" check-metadata --download-dir "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"

# 2. HDF5 metadata: the pinned 64 KiB blocks that the superblock -> /identifier
#    -> /general/devices/Microscope -> /acquisition/OnePhotonSeries/data ->
#    full chunk B-tree walk reads. meta-plan reports any block still missing
#    (pinned first, then whatever the walk needs); normally one round.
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

# 3. One exact byte range per block chunk (meta-plan already re-derived every
#    chunk address/size from the B-tree and matched chunks.tsv).
n=0
while IFS=$'\t' read -r asset_id _t0 start end url total etag local_path; do
  [ "$asset_id" != "asset_id" ] || continue
  fetch_range "$url" "$start" "$end" "$DOWNLOAD_DIR/$local_path" "$total" "$etag"
  n=$((n + 1))
done < "$DOWNLOAD_DIR/chunk_ranges.tsv"
echo "chunk ranges fetched=$n"

# 4. Semantic validation: every chunk inflates to exactly 27*608*608 bytes,
#    matches its pinned SHA-256 (when pinned) and is not constant; SHA-256
#    per chunk in inventory.tsv.
"${TOOL[@]}" inventory --download-dir "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"
chunks="$(tail -n +2 "$DOWNLOAD_DIR/inventory.tsv" | wc -l)"
chunk_bytes="$(awk -F'\t' 'NR>1{s+=$4} END{print s}' "$DOWNLOAD_DIR/inventory.tsv")"
[ "$chunks" = "$EXPECTED_CHUNKS" ] || die "inventory has $chunks chunks, expected $EXPECTED_CHUNKS"
[ "$chunk_bytes" = "$EXPECTED_CHUNK_BYTES" ] || die "chunk bytes $chunk_bytes != $EXPECTED_CHUNK_BYTES"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
