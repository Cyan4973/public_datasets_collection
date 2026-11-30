#!/usr/bin/env bash
# Range-fetch /analysis/ThresholdCrossings/{data,timestamps} (plus the HDF5
# metadata needed to locate them) from 60 equal-rank-spaced session NWB files of
# the published DANDI:001201 (LINK) version 0.261026.1912. Never fetches whole
# files; SpikingBandPower and kinematics are never fetched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dandi_001201_link_utah_threshold_crossings_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
API="https://api.dandiarchive.org/api/dandisets/001201/versions/0.261026.1912"
MAX_META_ROUNDS=40

mkdir -p "$DOWNLOAD_DIR/metadata" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# shellcheck source=scripts/range_lib.sh
source "$RECIPE_DIR/scripts/range_lib.sh"
export PYTHONDONTWRITEBYTECODE=1
TOOL=(python3 "$RECIPE_DIR/scripts/link_tc.py")

python3 "$RECIPE_DIR/scripts/selftest.py"

# 1. Live license, access status, full asset listing (the equal-rank selection
#    is recomputed from it) and per-asset identity of the 60 pinned sessions.
fetch_small "$API/" "$DOWNLOAD_DIR/metadata/dandiset_version.json" 2000000
fetch_small "$API/assets/?page_size=1000&order=path" "$DOWNLOAD_DIR/metadata/assets_listing.json" 5000000
for asset_id in $(tail -n +2 "$RECIPE_DIR/sessions.tsv" | cut -f3); do
  fetch_small "$API/assets/$asset_id/" "$DOWNLOAD_DIR/metadata/asset_$asset_id.json" 1000000
done
"${TOOL[@]}" check-metadata --download-dir "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"

# 2. HDF5 metadata: superblock -> root -> /analysis -> ThresholdCrossings ->
#    data / timestamps headers, over 64 KiB blocks, fetching each block the
#    parser reports missing until every session resolves (about 7 rounds,
#    6-7 blocks per session, ~25 MB in total). meta-plan stops on any chunked,
#    filtered, reshaped or re-described dataset instead of guessing.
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

# 3. Exact contiguous spans: ThresholdCrossings/data (8 x T x 96 bytes) and
#    ThresholdCrossings/timestamps (8 x T bytes) per session; 120 ranges,
#    1,127,157,072 bytes (meta-plan already enforced every address pin).
while IFS=$'\t' read -r asset_id _kind start end url total etag local_path; do
  [ "$asset_id" != "asset_id" ] || continue
  fetch_range "$url" "$start" "$end" "$DOWNLOAD_DIR/$local_path" "$total" "$etag"
done < "$DOWNLOAD_DIR/data_ranges.tsv"

# 4. Semantic validation: every data value must be a finite integer in 0..255,
#    timestamps strictly stepping by >= one 20 ms bin with the pinned number of
#    pauses; record the SHA-256 of every span.
"${TOOL[@]}" inventory --download-dir "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
