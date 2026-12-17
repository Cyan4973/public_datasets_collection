#!/usr/bin/env bash
# Range-fetch the event_timeseries/data matrices (plus the HDF5 metadata blocks
# needed to locate them) of 4 pinned NWB sessions of the published DANDI:001461
# version 0.260918.1833. Never fetches whole 1-1.5 GB NWB files.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dandi_001461_openscope_texture_l0_events_f32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
API="https://api.dandiarchive.org/api/dandisets/001461/versions/0.260918.1833"
MAX_META_ROUNDS=40
EXPECTED_DATA_BYTES=382353608

mkdir -p "$DOWNLOAD_DIR/metadata" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# shellcheck source=scripts/range_lib.sh
source "$RECIPE_DIR/scripts/range_lib.sh"
export PYTHONDONTWRITEBYTECODE=1
TOOL=(python3 -I "$RECIPE_DIR/scripts/texture_events.py")

python3 -I "$RECIPE_DIR/scripts/selftest.py"

# 1. Live license, access status, asset listing and per-asset identity
#    (published, immutable version).
fetch_small "$API/" "$DOWNLOAD_DIR/metadata/dandiset_version.json" 2000000
fetch_small "$API/assets/?page_size=1000&order=path" "$DOWNLOAD_DIR/metadata/assets_listing.json" 5000000
for asset_id in $(tail -n +2 "$RECIPE_DIR/sessions.tsv" | cut -f3); do
  fetch_small "$API/assets/$asset_id/" "$DOWNLOAD_DIR/metadata/asset_$asset_id.json" 1000000
done
"${TOOL[@]}" check-metadata --download-dir "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"

# 2. HDF5 metadata: the pinned 64 KiB blocks (59-62 per file, ~15.9 MB total)
#    that the superblock -> /identifier -> /processing -> <plane> ->
#    event_timeseries -> data/rois/timestamps walk reads. meta-plan reports
#    any block still missing (pinned first, then whatever the walk needs);
#    normally one round suffices.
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

# 3. One exact contiguous byte range per imaging plane: the whole
#    [frames x ROIs] float32 event matrix (32 ranges, 382,353,608 bytes;
#    meta-plan already enforced every structural pin).
while IFS=$'\t' read -r asset_id _plane start end _length url total etag local_path; do
  [ "$asset_id" != "asset_id" ] || continue
  fetch_range "$url" "$start" "$end" "$DOWNLOAD_DIR/$local_path" "$total" "$etag"
done < "$DOWNLOAD_DIR/data_ranges.tsv"

# 4. Semantic validation of every plane range (size, float32 decode, not all
#    zero, has positive events) and its SHA-256.
"${TOOL[@]}" inventory --download-dir "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"
data_bytes="$(awk -F'\t' 'NR>1{s+=$5} END{print s}' "$DOWNLOAD_DIR/inventory.tsv")"
[ "$data_bytes" = "$EXPECTED_DATA_BYTES" ] || die "plane bytes $data_bytes != $EXPECTED_DATA_BYTES"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
