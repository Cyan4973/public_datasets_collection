#!/usr/bin/env bash
# Range-fetch, from each of the 27 pinned high-gain NWB recordings of the
# published DANDI:001132 version 0.241130.1903, the two HDF5 chunks of
# acquisition/ElectricalSeries/data that form the fixed window (time-chunk
# row 0 x channel-chunks 0-1 = frames 0-78,124 x electrode columns 0-127), plus
# the HDF5 metadata needed to locate and validate them. Whole files
# (1.8-6.3 GB each) are never fetched; nothing else (electrode table, subject
# and session metadata, other chunks) is fetched either.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dandi_001132_maxone_hdmea_hippocampal_slice_raw_adc_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
API="https://api.dandiarchive.org/api/dandisets/001132/versions/0.241130.1903"
MAX_META_ROUNDS=300

mkdir -p "$DOWNLOAD_DIR/metadata" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# shellcheck source=scripts/range_lib.sh
source "$RECIPE_DIR/scripts/range_lib.sh"
export PYTHONDONTWRITEBYTECODE=1
TOOL=(python3 "$RECIPE_DIR/scripts/mea.py")
ARGS=(--download-dir "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR")

python3 "$RECIPE_DIR/scripts/selftest.py"

# 1. Live license, access, the 69-asset listing and the 27 selected asset records.
fetch_small "$API/" "$DOWNLOAD_DIR/metadata/dandiset_version.json" 2000000
fetch_small "$API/assets/?page_size=1000&order=path" "$DOWNLOAD_DIR/metadata/assets_listing.json" 5000000
for asset_id in $(tail -n +2 "$RECIPE_DIR/selection.tsv" | cut -f1); do
  fetch_small "$API/assets/$asset_id/" "$DOWNLOAD_DIR/metadata/asset_$asset_id.json" 1000000
done
"${TOOL[@]}" check-metadata "${ARGS[@]}"

# 2. HDF5 metadata walk: superblock -> root -> acquisition -> ElectricalSeries ->
#    data (+ starting_time) and the WHOLE v1 chunk B-tree of data, over 64 KiB
#    blocks of the public S3 blob, fetching each block the parser reports
#    missing (one per recording per round) until all 27 recordings resolve
#    (about 15-60 blocks per file, ~56 MB in total). meta-plan stops on any
#    change of dtype, chunk shape, filter, conversion (high gain only), rate,
#    chunk grid or pinned chunk address instead of guessing.
complete=0
for round in $(seq 1 "$MAX_META_ROUNDS"); do
  set +e
  "${TOOL[@]}" meta-plan "${ARGS[@]}"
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

# 3. The deflate-compressed chunks themselves: 54 exact byte ranges,
#    176,495,383 bytes (addresses and sizes enforced against selection.tsv by
#    meta-plan; every 206 must carry the pinned Content-Range total and ETag).
while IFS=$'\t' read -r asset_id _chunk start end url total etag local_path; do
  [ "$asset_id" != "asset_id" ] || continue
  fetch_range "$url" "$start" "$end" "$DOWNLOAD_DIR/$local_path" "$total" "$etag"
done < "$DOWNLOAD_DIR/data_ranges.tsv"

# 4. Semantic validation: every chunk must inflate to exactly 10,000,000 bytes
#    (78,125 frames x 64 electrodes x uint16), codes within 10 bits, value
#    policy; records the SHA-256 of every compressed chunk in range_sha256.tsv.
"${TOOL[@]}" inventory "${ARGS[@]}"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
